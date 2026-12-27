"""Text must stay text and code must stay code, in every language the index accepts."""

import re
import time
import unittest

from workmesh.lexer import lex

TEXT = "Cliente_Privado"

# One file per language. Each literal, comment or markup form holds the canary next to the quotes
# that used to swap text and code. `after` is declared last, so an inversion would hide it.
SAMPLES = {
    "page.tsx": """
        import { Card } from './card'
        export function View<T extends Row>({ total }: Props<T>) {
          // it's Cliente_Privado
          const label = `a ${total ? `Cliente_Privado "` : 'Cliente_Privado'} b`
          return (
            <Card<Row> title="Don't Cliente_Privado" onPick={(x) => x / 2 / total}>
              Don't call Cliente_Privado {/* it's Cliente_Privado */}
              {total > 1 && <b>it's {label.replace(/['"`]Cliente_Privado/g, '')}</b>}<br />
              <>"Cliente_Privado</>
            </Card>
          )
        }
        export const after = <T,>(x: T) => x""",
    "node.mjs": """#!/usr/bin/env node -- Don't Cliente_Privado
        const half = (a + b) / 2, rest = list[0] / half
        if (half) /it's Cliente_Privado/.test(rest)
        const all = ['Cliente_Privado', /[/'"]Cliente_Privado/i, `Cliente_Privado\\``]
        export function after() {}""",
    "page.vue": """<!-- <script> Don't Cliente_Privado </script> -->
        <template><p title="a > 'b">Don't {{ Cliente_Privado }}</p></template>
        <script setup lang="ts" generic="T extends Array<string>">
        const v = 'Cliente_Privado'
        function after() {}
        </script>
        <style>/* it's Cliente_Privado */</style>""",
    "page.svelte": """<script context="module">export const v = "Cliente_Privado"</script>
        <h1>Don't {Cliente_Privado}</h1>
        <script lang="ts">export function after() {}</script>""",
    "one.sql": """
        -- it's Cliente_Privado
        \\echo Don't Cliente_Privado
        insert into orders values ('it''s Cliente_Privado', e'\\'Cliente_Privado', 'C:\\dir');
        comment on table orders is $$It's Cliente_Privado$$;
        create function f() returns void language plpgsql as $body$ begin
          perform format($q$ Don't Cliente_Privado $q$); /* a /* ' */ Cliente_Privado */
        end $body$;
        copy people (id, name) from stdin;
1	Don't Cliente_Privado
\\.
        alter table "public".after drop column tax;""",
    "a.rs": """
        /* a /* ' */ Cliente_Privado */
        fn first<'a>(x: &'a str) -> char { '"' }
        let v = (r#"it's "Cliente_Privado"#, b'\\'', "Cliente_Privado
        ' Cliente_Privado");
        pub fn after() {}""",
    "a.go": """
        var v = `C:\\` + "\\"Cliente_Privado" + string('"') // Don't Cliente_Privado
        func after() {}""",
    "a.java": '''
        String v = """
            "Cliente_Privado" and 'one \\""" Cliente_Privado""" + '"' + "Don't Cliente_Privado";
        class after {}''',
    "a.kt": '''
        val v = "a ${map["Cliente_Privado"]?.let { "Cliente_Privado" }} ' b" + '"' + """Don't "Cliente_Privado""""
        val path = """C:\\""" + "it's Cliente_Privado"
        fun `Don't Cliente_Privado`() {}
        fun after() {}''',
    "a.swift": """
        let v = "a \\(dict["Cliente_Privado"] ?? "Cliente_Privado") b" + #"it's "Cliente_Privado"#
        func after() {}""",
    "a.scala": """
        val v = s"a ${m("Cliente_Privado")} b"; val s = 'symbol; val c = '"' // Cliente_Privado
        class after""",
    "a.dart": """
        final v = 'a ${m['Cliente_Privado']} b' + r'\\' + '''Don't Cliente_Privado''';
        class after {}""",
    "a.cs": '''
        #region Don't Cliente_Privado
        var v = $"a {m["Cliente_Privado"]} b" + @"C:\\" + $@"{m["Cliente_Privado"]}""Cliente_Privado";
        var raw = """ "Cliente_Privado" """ + '"';
        class after {}''',
    "a.cpp": """
        #error Don't Cliente_Privado
        // it continues \\
           Don't Cliente_Privado
        auto n = 1'000'000; auto v = R"x(it's )" Cliente_Privado)x"; printf("%"PRIu64, n);
        class after {};""",
    "a.php": """Don't Cliente_Privado
        <?php $v = "a {$m["Cliente_Privado"]} b"; # it's Cliente_Privado
        $w = <<<EOT
        Don't Cliente_Privado
        EOT; ?> Don't Cliente_Privado <?php
        function after() {}""",
    "a.rb": """
        v = "a #{h["Cliente_Privado"]} b" # it's Cliente_Privado
        w = <<~SQL.strip
          Don't Cliente_Privado
        SQL
        x = %w[Don't Cliente_Privado]; y = a / b; z = w.sub(/['"]Cliente_Privado/, $'.to_s)
        def after(id)""",
    "a.ex": """
        @doc ~S\\"\\"\\"
        Don't Cliente_Privado
        \\"\\"\\"
        v = "a #{m["Cliente_Privado"]} b" <> ~r/['"]Cliente_Privado/ # it's Cliente_Privado
        def after(x), do: x""".replace('\\"', '"'),
    "a.graphql": '''
        """Don't "Cliente_Privado" """
        type after { id: ID } # it's Cliente_Privado''',
    "a.proto": """
        option v = 'say "Cliente_Privado'; // it's Cliente_Privado
        message after {}""",
}


def words(view):
    return set(re.findall(r"[A-Za-z_]\w*", view))


class LexerTest(unittest.TestCase):
    def read(self, code, path="a.ts", doubt=False):
        plain, args, incomplete = lex(code, path)
        self.assertEqual(incomplete, doubt, (path, code[-90:]))
        for view in (plain, args):
            self.assertNotIn(TEXT, view)
            self.assertEqual(view.count("\n"), code.count("\n"))
            if doubt:
                self.assertFalse(view.strip())
        return plain, args

    def test_every_language_hides_text_and_keeps_the_code_after_it(self):
        for path, code in SAMPLES.items():
            with self.subTest(path=path):
                self.assertIn("after", words(self.read(code, path)[0]))
        names = words(self.read(SAMPLES["page.tsx"], "a.tsx")[0])
        self.assertLessEqual({"Card", "Row", "View", "label", "onPick", "replace", "total", "x"}, names)

    def test_a_file_cut_at_any_point_reveals_nothing(self):
        for path, code in SAMPLES.items():
            for end in range(0, len(code), 3):
                views = lex(code[:end], path)
                self.assertNotIn(TEXT, views[0] + views[1], (path, code[:end][-60:]))

    def test_losing_one_delimiter_of_a_literal_or_a_tag_is_noticed(self):
        for path, code in {
            "a.ts": "import a from 'b'\nconst v = 'Cliente_Privado', w = `Cliente_Privado`\nf(`x`, \"y\")",
            "b.ts": "const v = `one\nCliente_Privado two`\nconst w = `x\ny`",
            "a.tsx": "export const A = () => (\n<p>\nHola Cliente_Privado y\n</p>\n)\nexport const b = 1",
            "b.tsx": "const A = () => <i title='Hola Cliente_Privado'>Cliente_Privado{x}</i>\n",
        }.items():
            self.read(code, path)
            for m in re.finditer(r"""['"`<>{}/]""", code):
                with self.subTest(path=path, broken=code[: m.start()][-20:] + "|" + m[0]):
                    broken = code[: m.start()] + code[m.end() :]
                    if not (m[0] == ">" and code[m.start() - 1] == "="):
                        self.read(broken, path, doubt=True)

    def test_a_slash_divides_after_a_value_and_opens_a_pattern_elsewhere(self):
        for code in (
            "total / rate / after",
            "(total + 1) / rate / after",
            "list[0] / rate / after",
            "total! / rate / after",
            "i++ / rate / after",
            "'a'.length / rate / after // it's",
            "a.return / rate / after",
            "`${a / b}` + a / rate / after",
        ):
            with self.subTest(code=code):
                self.assertLessEqual({"rate", "after"}, words(self.read(code)[0]))
        for code in (
            "return /it's Cliente_Privado/",
            "if (ok) /it's Cliente_Privado/.test(x)",
            "x = a && !/it's Cliente_Privado/.test(x)",
            "x = a ? /'Cliente_Privado/ : /[/\"]Cliente_Privado/",
            "const f = () => /* c */ /Cliente_Privado\\/'/g",
            "for (const x of /Cliente_Privado'/) {}",
        ):
            with self.subTest(code=code):
                self.assertIn("after", words(self.read(code + "\nfunction after() {}")[0]))

    def test_type_parameters_and_comparisons_are_not_tags(self):
        for code in (
            "type F = <T>(x: T) => T",
            "const f = <T extends Row>(x: T) => x",
            "const f = <const T,>(x: T) => x",
            "const [v] = useState<string | null>(null)",
            "const ok = a < b && c > d",
            "interface S { <T>(x: T): T }",
        ):
            with self.subTest(code=code):
                self.assertIn("after", words(self.read(code + "\nconst after = 'it'", "a.tsx")[0]))
        self.assertIn("after", words(self.read("const x = <T>value\nconst after = <any>'<p>'")[0]))

    def test_a_value_changes_its_mark_and_a_comment_or_quote_style_does_not(self):
        first = self.read("export type Mode = 'a' | 'b'")[0]
        self.assertRegex(first, r"^export type Mode =  \d+  \|  \d+ $")
        self.assertEqual(first, self.read('export type Mode = "a" | "b"')[0])
        self.assertNotEqual(first, self.read("export type Mode = 'a' | 'c'")[0])
        self.assertNotEqual(self.read("type P = `/a/${Id}`")[0], self.read("type P = `/b/${Id}`")[0])
        view = "const a = <p>{}</p> // {}"
        self.assertEqual(*(self.read(view.replace("{}", w), "a.tsx")[0] for w in ("one", "it's two")))

    def test_arguments_keep_only_what_a_reader_asks_for(self):
        for code, kept in (
            ("import a from './a.js'; export * from \"@x/b\"", {"'./a.js'", '"@x/b"'}),
            ("import(/* webpackChunkName: 'Cliente_Privado' */ '../c')", {"'../c'"}),
            ("const d = require('d')", {"'d'"}),
            ("app.get('/orders/:id', h)", {"'/orders/:id'"}),
            ("fetch('/orders/' + id, { method: 'POST' })", {"'/orders/'", "'POST'"}),
            ("fetch('/orders?name=Cliente_Privado&key=1')", {"'/orders?'"}),
            (
                "fetch(`/orders/${order?.id}/${f('Cliente_Privado')}?q=${q}`)",
                {"`/orders/${order.id}/${}?`"},
            ),
            (
                "r({ source: '/api/:rest*', to: `${base}/:rest*` })",
                {"'/api/:rest*'", "`${base}/:rest*`"},
            ),
            ("res.json({ 'total': 'Cliente_Privado', \"tax\": 1 })", {"'total'", '"tax"'}),
            (
                "db.from('orders'); supabase\n  .rpc('read_orders', { a: 'Cliente_Privado' })",
                {"'orders'", "'read_orders'"},
            ),
            ("Buffer.from('Cliente_Privado', 'base64'); Array.from('abc')", set()),
            (
                "x = ['A', 'Cliente_Privado']; y = a ? 'Cliente_Privado' : 'b'; f('Cliente_Privado')",
                set(),
            ),
            ("log(`Cliente_Privado ${a} /orders`, /from 'x'/)", set()),
        ):
            with self.subTest(code=code):
                self.assertEqual(
                    set(re.findall(r"""'[^']*'|"[^"]*"|`[^`]*`""", self.read(code)[1])), kept
                )
        self.assertNotIn("/orders", self.read('const a = <a href="/orders">x</a>', "a.tsx")[1])
        sql = "select 'orders' from \"Orders\" join \"two words\" on '/orders' = ''"
        self.assertEqual(re.findall(r"""["'][^"']*["']""", self.read(sql, "a.sql")[1]), ['"Orders"'])

    def test_what_cannot_be_decided_is_blank_and_incomplete(self):
        for path, code in (
            ("a.ts", "const a = 'Cliente_Privado"),
            ("a.ts", "f('Don't Cliente_Privado', 'x')"),
            ("a.ts", "const v = 'The clients' Cliente_Privado and users' names'"),
            ("a.ts", "function f() {}\n/Cliente_Privado/.test(x)"),
            ("a.ts", "f({ a: 1"),
            ("a.ts", "f(})"),
            ("a.tsx", "const a = <p>Hola <b>Cliente_Privado</p></b>"),
            ("a.tsx", "const a = <Trans>(Hola Cliente_Privado"),
            ("a.tsx", "const a = (\n  Cliente_Privado text\n </p></div>)"),
            ("a.tsx", "const a = <a b={<c/>} d=<e/>>Cliente_Privado</a>"),
            ("a.vue", "<script>\nconst a = 'Cliente_Privado'"),
            ("a.vue", "<script lang=\"coffee\">\na = 'Cliente_Privado'</script>"),
            ("a.sql", "insert into t values ('it\\'s Cliente_Privado', 'x')"),
            ("a.sql", "create function f() language plpython3u as $$ # Cliente_Privado\n$$"),
            ("a.sql", "select $$Cliente_Privado"),
            ("a.sql", "copy t from stdin;\n1\tCliente_Privado"),
            ("a.kt", 'val a = """Cliente_Privado'),
            ("a.rb", "f(<<~A, <<~B)\n a\nA\n Don't Cliente_Privado\nB\n"),
            ("a.py", "a = 'Cliente_Privado'"),
            ("Cliente_Privado", "Cliente_Privado"),
        ):
            with self.subTest(path=path, code=code):
                self.read(code, path, doubt=True)

    def test_line_breaks_of_other_systems_end_a_comment(self):
        for eol in ("\r\n", "\r", "\u2028"):
            plain, _, incomplete = lex(f"// it's{eol}const a = `x{eol}y`{eol}const after = 1", "a.ts")
            self.assertEqual(
                (plain, incomplete), (lex("//\nconst a = `x\ny`\nconst after = 1", "a.ts")[0], False)
            )
        self.assertTrue(lex("\ufeffexport type A = 1", "a.ts")[0].startswith("export"))

    def test_time_grows_with_size_even_for_unfinished_input(self):
        def seconds(unit, path, size):
            code = unit * (size // len(unit))
            start = time.perf_counter()
            lex(code, path)
            return time.perf_counter() - start

        units = {
            "a.ts": ("  cell_0: 'a' | 'b'\n", "`${", "f(", "'\\'", "`/a/${b}`", "x / y; ", "/a\\/"),
            "a.tsx": ("=<a>x</a>;", "=<T>(", "<a b='", "=<A<B", "<a>{"),
            "a.vue": ("<a '", "<!--", "<script>"),
            "a.sql": ("as $$", "$a$", "from stdin ", "/*", "''"),
            "a.cs": ('"""', '$"{', '@"x" $"'),
            "a.rb": ("<<A\n", "=begin\n", "%w(", " /a"),
            "a.swift": ("#", '"\\('),
            "a.cpp": ("1.", 'R"a(" '),
        }
        for path, group in units.items():
            for unit in group:
                with self.subTest(path=path, unit=unit):
                    small = min(seconds(unit, path, 24 << 10) for _ in range(3))
                    # Eight times the size: 8x when linear, 64x when quadratic.
                    self.assertLess(seconds(unit, path, 192 << 10), 24 * small + 0.25)
        self.assertLess(seconds(units["a.ts"][0], "a.ts", 1 << 20), 8)
