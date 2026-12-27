"""Separate program text from code before any other module reads it.

`plain` is the code with an opaque number in place of each literal. `args` also keeps the few
short literals that name a module, route, response key, HTTP method, table or SQL identifier.
A quote that can be read two ways may have swapped text and code from any earlier point, so a
file in doubt yields blank lines and `incomplete`, as a Python file with a syntax error does.
"""

from __future__ import annotations

import re
from functools import cache

from .privacy import digest

MAX_DEPTH = 1000
_NEWLINE = re.compile("\r\n?|[\u2028\u2029]")
_SHEBANG = re.compile(r"\ufeff?(?:#!(?!\[)[^\n]*)?")

# Every repeated group below starts with a character its neighbour excludes, so a failed match
# costs linear time.
_SINGLE = r"'[^'\\\n]*(?:\\.[^'\\\n]*)*'"
_DOUBLE = _SINGLE.replace("'", '"')
_LINE = r"//[^\n]*"
_BLOCK = r"/\*[^*]*\*+(?:[^/*][^*]*\*+)*/"
_NESTED = rf"/\*[^*/]*(?:(?:\*(?!/)|/(?!\*)|{_BLOCK})[^*/]*)*\*/"

# JavaScript. A word glued to a closing quote means that the quote was an apostrophe.
_CLOSED = r"(?![ \t]*(?!(?:as|in|instanceof|satisfies|extends|with|assert)\b)[\w$])"
_TOKENS = {
    markup: re.compile(
        rf"(?P<text>(?:{_SINGLE}|{_DOUBLE}){_CLOSED})|(?P<note>{_LINE}|{_BLOCK})|[{marks}]", re.DOTALL
    )
    for markup, marks in ((False, "(){}/`'\""), (True, "(){}/`'\"<"))
}
_TEMPLATE = re.compile(rf"([^`\\$]*(?:(?:\\.|\$(?!\{{))[^`\\$]*)*)(?:(`){_CLOSED}|\$\{{)", re.DOTALL)
_PATTERN = re.compile(
    r"/(?![*/])[^\\/\[\n]*(?:(?:\\[^\n]|\[[^\]\\\n]*(?:\\[^\n][^\]\\\n]*)*\])[^\\/\[\n]*)*/[a-z]*(?![\w$])"
)
_PREFIX = re.compile(
    r"(?:^|[^\w$.#])(?:return|typeof|instanceof|in|of|new|delete|void|throw|case|do|else|yield|"
    r"await|default)$"
)
_CONTROL = re.compile(r"(?:^|[^\w$.#])(?:if|while|for|with)\s*$")
_TAG = re.compile(
    r"""<((?:[^\W\d]|\$)[\w$.:-]*|(?=>))(?:<[^<>;()"'`]*(?:<[^<>;()"'`]*>[^<>;()"'`]*)*>)?(>\s*\()?"""
)
_SIGNATURE = re.compile(r"\s*(?:\)|[{\[]|(?:\.{3})?[\w$]+\s*\??\s*:)")
_PARAMETERS = re.compile(r"<(?:const\s+)?[\w$]+\s*(?:,|=|extends\s+(?![=/>]))")
_ATTRIBUTE = re.compile(
    rf"""[\w$:.\s-]*(?:=\s*(?P<text>"[^"]*"|'[^']*')(?=[\s/>])|(?P<note>{_LINE}|{_BLOCK})|"""
    r"(?P<hole>(?:=\s*)?\{)|(?P<end>/?>))"
)
_CHILD = re.compile(r"[^<{}]*")
_CLOSING = re.compile(r"</\s*([\w$.:-]*)\s*>")

# Vue and Svelte pages.
_ELEMENT = re.compile(r"<!--|<(script\b|[a-z])", re.IGNORECASE)
_OPENING = re.compile(r"""[^>"']*(?:(?:"[^"]*"|'[^']*')[^>"']*)*>""")
_SCRIPT_END = re.compile(r"</script\s*>", re.IGNORECASE)
_LANG = re.compile(r"""\blang\s*=\s*["']?(\w+)""")

# The only positions where a literal stays readable in `args`.
_ROUTE = re.compile(r"(?:\$\{[\w$.\[\]]*\})?/[\w/.~:{}$<>\[\]*+-]*(?:[?#]|\Z)")
_REFERENCE = re.compile(r"[\w$.\[\]]*")
_COLON = re.compile(r"\s*:")
_PLACES = (
    (re.compile(r"[./@~\w-]{1,180}"), re.compile(r"(?:\bfrom|\b(?:import|require)\s*\(?)\s*$")),
    (re.compile(r"(?i)get|post|put|patch|delete|head|options"), re.compile(r"\bmethod\s*:\s*$")),
    (
        re.compile(r"(?:\w{1,64}\.)?\w{2,64}"),
        re.compile(r"(?:\b[a-z_$][\w$]*|[)\]!])\s*\??\.\s*(?:from|table|rpc)\s*\(\s*$"),
    ),
)
_KEY, _FIELD = re.compile(r"[A-Za-z_]\w{0,62}"), re.compile(r"[{,]\s*$")


class _Ambiguous(Exception):
    """Two readings are possible, or the file is unfinished."""


def _mark(text):
    return f" {int(digest(text)[:16], 16)} "


class _Views:
    """Both results, written side by side."""

    def __init__(self, code):
        self.code = code
        self.plain, self.args = [], []
        self.done = 0

    def copy(self, end):
        chunk = self.code[self.done : end]
        self.plain.append(chunk)
        self.args.append(chunk)
        self.done = end

    def write(self, start, end, plain=" ", args=" "):
        """Replace code[start:end], keeping its line breaks."""
        self.copy(start)
        lines = "\n" * self.code.count("\n", start, end)
        self.plain.append(plain + lines)
        self.args.append(args + lines)
        self.done = end

    def argument(self, start, end):
        """The literal itself where a module, route, key, method or table is read."""
        text, quote = self.code[start + 1 : end - 1], self.code[start]
        if not text or len(text) > 240 or quote not in "'\"`":
            return " "
        route = _ROUTE.match(text)
        if route:
            return quote + route[0] + quote
        before = self.code[max(self.done, start - 48) : start]
        for chunk in reversed(self.args[-3:]):  # a comment may stand in between
            if len(before) >= 48:
                break
            before = chunk[-48:] + before
        for shape, place in _PLACES:
            if shape.fullmatch(text) and place.search(before):
                return quote + text + quote
        if _COLON.match(self.code, end) and _KEY.fullmatch(text) and _FIELD.search(before):
            return quote + text + quote
        return " "


_VALUE, _OPERATOR, _BRACE = -1, -2, -3  # what came before; from 0 on, the opener of a closed `(`


class _Script:
    """JavaScript and TypeScript, where markup, templates and patterns may hold loose quotes."""

    def __init__(self, out, end, markup):
        self.out, self.code, self.pos, self.end = out, out.code, out.done, end
        self.search = _TOKENS[markup].search
        self.stack = []
        self.before = _OPERATOR
        self.closing = None

    def read(self):
        modes = {"`": self.template, "<": self.attributes, ">": self.children}
        while self.stack or self.pos < self.end:
            if len(self.stack) > MAX_DEPTH:
                raise _Ambiguous
            modes.get(self.stack[-1][0] if self.stack else "", self.tokens)()
        self.out.copy(self.end)

    def tokens(self):
        """Read code up to a template, an element or the end of the enclosing hole."""
        code, end, out, stack = self.code, self.end, self.out, self.stack
        pos = since = self.pos
        before = self.before
        while True:
            m = self.search(code, pos, end)
            if not m:
                if stack:
                    raise _Ambiguous
                self.pos = end
                return
            at, pos = m.span()
            mark = m.lastgroup or m[0]
            if mark == "text":
                out.write(at, pos, _mark(code[at + 1 : pos - 1]), out.argument(at, pos))
                before = _VALUE
            elif mark == "note":
                if code[since:at].strip():
                    before = _VALUE if self.operand(since, at, before) else _OPERATOR
                out.write(at, pos)
            elif mark in "({":
                stack.append((mark, at))
                before = _OPERATOR
                if len(stack) > MAX_DEPTH:
                    raise _Ambiguous
            elif mark in ")}":
                opener, opened = stack.pop() if stack else ("", 0)
                if (opener == "(") != (mark == ")") or not opener:
                    raise _Ambiguous
                if opener in "({":
                    before = opened if mark == ")" else _BRACE
                else:
                    if opener == "$":
                        out.copy(at)
                        stack[-1][1].append(code[opened:at] if at - opened < 64 else "()")
                    self.pos = pos
                    return
            elif mark == "`":
                out.copy(at)
                stack.append((mark, [], len(out.args)))
                self.pos = pos
                return
            elif mark not in "/<" or code.startswith("</", at):
                raise _Ambiguous  # a quote without its pair, or a closing tag without its element
            elif self.operand(since, at, before):
                before = _OPERATOR
            elif mark == "/":
                m = _PATTERN.match(code, at, end)
                if not m:
                    raise _Ambiguous
                pos = m.end()
                out.write(at, pos, _mark(m[0]))
                before = _VALUE
            elif self.element(at):
                return
            else:
                before = _OPERATOR
            since = pos

    def operand(self, start, at, before):
        """Whether a value ends at `at`: then a slash divides and an angle bracket compares."""
        gap = self.code[start:at].rstrip()
        if gap.endswith("!"):
            gap = gap.rstrip("!")  # `total! / 2` asserts, `&& !/x/` negates
            if gap[-1:].isspace():
                return False
        if gap:
            last = gap[-1]
            value = last.isalnum() or last in "_$]." or gap.endswith(("++", "--"))
            return value and not _PREFIX.search(gap[-11:])
        if before == _BRACE:
            raise _Ambiguous
        if before >= 0:
            return not _CONTROL.search(self.code, max(0, before - 16), before)
        return before == _VALUE

    def template(self):
        _, parts, first = self.stack[-1]
        m = _TEMPLATE.match(self.code, self.pos, self.end)
        if not m:
            raise _Ambiguous
        start, self.pos = self.out.done, m.end()
        left, right = ")" if parts else "", "" if m[2] else "("
        self.out.write(start, self.pos, left + _mark(m[1]) + right, left + " " + right)
        parts.append(m[1])
        if right:
            self.stack.append(("$", self.pos))
            self.before = _OPERATOR
            return
        self.stack.pop()
        self.before = _VALUE
        if len(parts) > 32:
            return
        for i in range(1, len(parts), 2):
            name = parts[i].strip().replace("?.", ".")
            parts[i] = "${" + (name if _REFERENCE.fullmatch(name) else "") + "}"
        route = _ROUTE.match("".join(parts))
        if route and len(route[0]) <= 240:
            args = self.out.args
            lines = "".join(args[first:]).count("\n")
            args[first:] = ["`" + route[0] + "`" + "\n" * lines] + [""] * (len(args) - first - 1)

    def element(self, at):
        """Enter a tag, unless the angle bracket opens type parameters."""
        m = _TAG.match(self.code, at, self.end)
        if not m or _PARAMETERS.match(self.code, at, self.end):
            return False
        if m[2]:  # `<T>(` is a generic signature when nothing closes it
            if self.closing is None:
                self.closing = {c[1]: c.start() for c in _CLOSING.finditer(self.code)}
            if self.closing.get(m[1], -1) < at:
                if m[1][:1].isupper() and _SIGNATURE.match(self.code, m.end()):
                    return False
                raise _Ambiguous
        self.stack.append(("<", m[1]))
        self.pos = m.start(2) if m[2] else m.end()
        return True

    def attributes(self):
        m = _ATTRIBUTE.match(self.code, self.pos, self.end)
        if not m:
            raise _Ambiguous
        kind, self.pos = m.lastgroup, m.end()
        if kind == "text":
            self.out.write(m.start(kind), self.pos, _mark(m[kind][1:-1]))
        elif kind == "note":
            self.out.write(m.start(kind), self.pos)
        elif kind == "hole":
            self.stack.append(("=", self.pos))
            self.before = _OPERATOR
        elif m[kind] == ">":
            self.stack[-1] = (">", self.stack[-1][1])
        else:
            self.stack.pop()
            self.before = _VALUE

    def children(self):
        code, start = self.code, self.pos
        stop = _CHILD.match(code, start, self.end).end()
        if code[start:stop].strip():
            self.out.write(start, stop)
        if code.startswith("{", stop, self.end):
            self.pos = stop + 1
            self.stack.append(("=", self.pos))
            self.before = _OPERATOR
            return
        m = _CLOSING.match(code, stop, self.end)
        if m and m[1] == self.stack[-1][1]:
            self.stack.pop()
            self.pos = m.end()
            self.before = _VALUE
        elif m or not self.element(stop):
            raise _Ambiguous


def _component(out):
    """Vue and Svelte: script blocks are code, the rest of the page is text."""
    code, pos = out.code, 0
    while True:
        m = _ELEMENT.search(code, pos)
        if not m:
            break
        if not m[1]:
            pos = code.find("-->", m.end()) + 3
            if pos < 3:
                raise _Ambiguous
            continue
        tag = _OPENING.match(code, m.end())
        if not tag:
            raise _Ambiguous
        pos = tag.end()
        if len(m[1]) == 1 or tag[0].endswith("/>"):
            continue
        stop, lang = _SCRIPT_END.search(code, pos), _LANG.search(tag[0])
        lang = lang[1] if lang else "js"
        if not stop or lang not in ("js", "jsx", "ts", "tsx"):
            raise _Ambiguous
        out.write(out.done, pos)
        _Script(out, stop.start(), lang.endswith("x")).read()
        pos = stop.end()
    out.write(out.done, len(code))


_SQL = re.compile(
    rf"(?P<note>--[^\n]*|^[ \t]*#(?![>=-])[^\n]*|^[ \t]*\\[a-z!][^\n]*|{_NESTED})|(?P<text>\be'[^'\\]*(?:(?:\\.|'')[^'\\]*)*'(?!\w)|(?<=escape )'\\'|"
    # A backslash before a quote closes the string in PostgreSQL and continues it in MySQL.
    r"'[^'\\]*(?:(?:''|\\(?:\\|(?![\\'])))[^'\\]*)*'(?!\w))|"
    r"""(?P<name>"[^"]*(?:""[^"]*)*"|`[^`]*`)|(?P<dollar>\$(?:[a-z_]\w*)?\$)|"""
    r"""(?P<rows>\bfrom\s+stdin\b)|(?P<trap>['"`]|/\*|\*/)""",
    re.DOTALL | re.IGNORECASE | re.MULTILINE,
)
_BODY = re.compile(r"\b(?:as|do(?:\s+language\s+\w+)?)\s*$", re.IGNORECASE)
_FOREIGN = re.compile(r"\blanguage\s+'?pl(?:v8|js|python|perl|tcl|java|lua|rust|r|sh)", re.IGNORECASE)
_ROWS_END = re.compile(r"^\\\.[ \t]*$", re.MULTILINE)


def _sql(out):
    code, pos, body = out.code, 0, ""
    foreign = _FOREIGN.search(code)
    while True:
        m = _SQL.search(code, pos)
        if not m:
            break
        (at, pos), kind = m.span(), m.lastgroup
        if kind == "note":
            out.write(at, pos)
        elif kind == "text":
            out.write(at, pos, _mark(m[0]))
        elif kind == "name":
            simple = _KEY.fullmatch(code, at + 1, pos - 1)
            out.write(at, pos, _mark(m[0]), m[0] if simple else " ")
        elif kind == "dollar" and m[0] == body:
            body = ""
        elif kind == "dollar" and not body and _BODY.search(code, max(0, at - 48), at):
            if foreign:
                raise _Ambiguous
            body = m[0]
        elif kind == "dollar":
            stop = code.find(m[0], pos)
            if stop < 0:
                raise _Ambiguous
            pos = stop + len(m[0])
            out.write(at, pos, _mark(code[at:pos]))
        else:
            stop = _ROWS_END.search(code, pos) if kind == "rows" else None
            if not stop:
                raise _Ambiguous
            out.write(pos, stop.end(), ";", ";")
            pos = stop.end()
    if body:
        raise _Ambiguous


def _hole(start, left=r"\{", right=r"\}"):
    """An interpolation with whole strings and up to three levels of brackets inside."""
    item = rf"""[^"'\n{left}{right}]|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'"""
    body = f"(?:{item})*"
    for _ in range(3):
        body = f"(?:{item}|{left}{body}{right})*"
    return start, start + body + right


def _string(quote, lead="", hole=("(?!)", "(?!)"), lines=False):
    """A string whose holes, announced by the character `lead`, may contain the same quote."""
    run = rf"[^{quote}\\{lead}" + ("]*" if lines else r"\n]*")
    loose = rf"\\.|[{lead}]" if lead else r"\\."
    return rf"(?!{quote}{{3}}){quote}{run}(?:(?:{hole[1]}|(?!{hole[0]})(?:{loose})){run})*{quote}(?!\w)"


_CHAR = r"'(?:[^'\\\n]|\\[^\n][^'\n]{0,9})'"
_TRIPLE = r'"""[^"\\]*(?:(?:\\.|"(?!""))[^"\\]*)*"{3,}'
_VERBATIM = r'"""[^"]*(?:"(?!"")[^"]*)*"{3,}'  # the same quotes, where a backslash escapes nothing
_TRIPLES = _TRIPLE + "|" + _TRIPLE.replace('"', "'")
_TICKS = "`[^`]*`"
_PLAIN = r'(?!"{3})' + _DOUBLE + r"(?!\w)"
_DOLLAR = _string('"', "$", _hole(r"\$\{"))
_HASHED = _string('"', "#", _hole(r"#\{"), lines=True)
_BRACES = _hole(r"\{(?!\{)")[1]
_BRACKETED = "|".join(  # one nested level, as in %r{a{2}}
    rf"{a}[^{a}{b}]*(?:{a}[^{a}{b}]*{b}[^{a}{b}]*)*{b}"
    for a, b in ((r"\(", r"\)"), (r"\[", r"\]"), (r"\{", r"\}"), ("<", ">"))
)
_BRACKETED = rf"(?:{_BRACKETED}|\|[^|]*\||/[^/]*/|![^!]*!)"
_HEREDOC = (  # with whatever follows the opener on its line; a second one there is not guessed
    r"""<<(?:[~-]|(?=["'`A-Z_]))(?P<raw>["'`]?)(?P<word>\w+)(?P=raw)(?:(?!<<[~-])[^\n])*\n"""
    r".*?^[ \t]*(?P=word)$"
)
_PAGE = r".*?(?:<\?(?:php\b|=)?|\Z)"
_DIRECTIVE = r"^[ \t]*#[ \t]*(?:region|endregion|error|warning|pragma)\b(?:[^\\\n]|\\.)*"
_QUOTES = r"""['"`]"""
_SLASHES = _QUOTES + r"|/\*|\*/"

# language: comments, literals, code that only looks like a quote, openers that must be understood.
# An opener that can scan to the end of the file belongs to the last group too, or a file full of
# unfinished ones would cost quadratic time.
_LANGUAGES = {
    "go": ([_LINE, _BLOCK], [_PLAIN, _TICKS, _CHAR], [], _SLASHES),
    "java": ([_LINE, _BLOCK], [_TRIPLE, _PLAIN, _CHAR], [], _SLASHES),
    "proto": ([_LINE, _BLOCK], [_PLAIN, _SINGLE], [], _SLASHES),
    "graphql": ([r"#[^\n]*"], [_TRIPLE, _PLAIN], [], _QUOTES),
    "kt": ([_LINE, _NESTED], [_VERBATIM, _DOLLAR, _CHAR, _TICKS], [], _SLASHES),
    "scala": ([_LINE, _NESTED], [_VERBATIM, _DOLLAR, _CHAR, _TICKS], [r"'[A-Za-z_]\w*"], _SLASHES),
    "swift": (
        [_LINE, _NESTED],
        [
            r'(?<!#)(?P<raw>#{1,4})".*?"(?P=raw)',
            _TRIPLE,
            _string('"', hole=_hole(r"\\\(", r"\(", r"\)")),
            _TICKS,
        ],
        [],
        _SLASHES + '|#"',
    ),
    "rs": (
        [_LINE, _NESTED],
        [r'\b[bc]?r(?P<raw>#{0,8})".*?"(?P=raw)', _string('"', lines=True), _CHAR],
        [r"'[A-Za-z_]\w*"],
        _SLASHES + r'|\b[bc]?r#{0,8}"',
    ),
    "dart": (
        [_LINE, _NESTED],
        [
            r"""\br(?P<raw>'{3}|"{3}).*?(?P=raw)|\br(?!'{3}|"{3})(?:'[^'\n]*'|"[^"\n]*")""",
            _TRIPLES,
            _DOLLAR,
            _string("'", "$", _hole(r"\$\{")),
        ],
        [],
        _SLASHES + r"""|\br['"]""",
    ),
    "cpp": (
        [r"//(?:[^\\\n]|\\.)*", _BLOCK, _DIRECTIVE],  # a final backslash continues the comment
        [
            r'\b(?:u8|[uUL])?R"(?P<raw>[^()\\\s]{0,16})\(.*?\)(?P=raw)"',
            _DOUBLE + r"(?:(?:PRI|SCN|_)\w+|sv?\b)?(?!\w)",
            _SINGLE + r"(?!\w)",
        ],
        [r"(?<![\w.])\d[\w.]{0,64}(?:'[\w.]{1,64})+"],
        _SLASHES + r'|\b(?:u8|[uUL])?R"',
    ),
    "cs": (
        [_LINE, _BLOCK, _DIRECTIVE],
        [
            r'(?<!\$)\${0,4}(?P<raw>"{3,9})(?!").*?(?P=raw)(?!")',
            r'@"[^"]*(?:""[^"]*)*"',
            rf'(?:\$@|@\$)"[^"{{]*(?:(?:""|\{{\{{|{_BRACES})[^"{{]*)*"',
            rf'\$"[^"\\{{\n]*(?:(?:\\.|\{{\{{|{_BRACES})[^"\\{{\n]*)*"',
            r'(?!"{3})' + _DOUBLE + r"(?:u8)?(?!\w)",
            _CHAR,
        ],
        [],
        _SLASHES + r'|[$@]{1,5}"',
    ),
    "php": (
        [r"\A" + _PAGE, r"\?>" + _PAGE, r"(?://|#(?!\[))(?:(?!\?>)[^\n])*", _BLOCK],
        [
            r"""<<<[ \t]*(?P<raw>["']?)(?P<word>[a-zA-Z_]\w*)(?P=raw)\n.*?^[ \t]*(?P=word)\b""",
            _string("'", lines=True),
            _string('"', "{$", _hole(r"(?:\{\$|\$\{)"), lines=True),
            _TICKS,
        ],
        [],
        _SLASHES + "|<<<",
    ),
    "rb": (
        [r"#[^\n]*", r"^=begin\b.*?^=end\b[^\n]*", r"^__END__$.*"],
        [
            _HEREDOC,
            r"%[wWiIqQrsx]?" + _BRACKETED + "[a-z]*",
            r"(?<=[(,=~!&|{\[;])[ \t]*/[^/\\]*(?:\\.[^/\\]*)*/[a-z]*",
            r"(?<=\s)/(?![\s=])[^/\\\n]*(?:\\.[^/\\\n]*)*/[a-z]*",
            _HASHED,
            _string("'", lines=True),
            _TICKS,
        ],
        [r"""\$["'`]"""],  # the match globals
        _QUOTES
        + r"""|<<[~-]?["'`A-Z_]|<<[~-]\w|%[wWiIqQrsx][^\w\s=]|\?["'#`]|^=begin\b|(?<=[(,=~!&|{\[;])[ \t]*/""",
    ),
    "ex": (
        [r"#[^\n]*"],
        [
            r"""~[a-zA-Z]+(?:(?P<raw>"{3}|'{3}).*?(?P=raw)|"[^"]*"|'[^']*'|""" + _BRACKETED + ")[a-z]*",
            _TRIPLES,
            _HASHED,
            _string("'", "#", _hole(r"#\{"), lines=True),
        ],
        [],
        _QUOTES + r"""|~[a-zA-Z]["'/|(\[{<]|\?["'#]""",
    ),
}
_FAMILY = {"kts": "kt", "exs": "ex", "gql": "graphql", "c": "cpp", "h": "cpp", "cc": "cpp", "hpp": "cpp"}
_MARKUP = {"ts": False, "mts": False, "cts": False}
_MARKUP.update(dict.fromkeys(("tsx", "js", "jsx", "mjs", "cjs"), True))


@cache
def _grammar(language):
    *forms, trap = _LANGUAGES[language]
    groups = [f"(?P<{name}>{'|'.join(f)})" for name, f in zip(("note", "text", "code"), forms) if f]
    return re.compile("|".join(groups) + f"|(?P<trap>{trap})", re.DOTALL | re.MULTILINE)


def _language(out, grammar):
    for m in grammar.finditer(out.code):
        (at, pos), kind = m.span(), m.lastgroup
        if kind == "trap":
            raise _Ambiguous
        if kind == "note":
            out.write(at, pos)
        elif kind == "text":
            out.write(at, pos, _mark(m[0]), out.argument(at, pos))


def lex(code, path):
    """Return (plain, args, incomplete) for one file. Nothing is imported or executed."""
    out = _Views(_NEWLINE.sub("\n", code))
    kind = path.rsplit(".", 1)[-1].lower()
    kind = _FAMILY.get(kind, kind)
    try:
        if kind in _MARKUP:
            out.write(0, _SHEBANG.match(out.code).end(), "", "")
            _Script(out, len(out.code), _MARKUP[kind]).read()
        elif kind in ("vue", "svelte"):
            _component(out)
        elif kind == "sql":
            _sql(out)
        elif kind in _LANGUAGES:
            _language(out, _grammar(kind))
        else:
            raise _Ambiguous
    except _Ambiguous:
        blank = "\n" * out.code.count("\n")
        return blank, blank, True
    out.copy(len(out.code))
    return "".join(out.plain), "".join(out.args), False
