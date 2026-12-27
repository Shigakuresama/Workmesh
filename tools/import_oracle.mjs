// Test utility only. check_imports.py supplies the verified compiler and bounded input.
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const ts = createRequire(import.meta.url)(process.argv[2]);
const { samples, names } = JSON.parse(readFileSync(0, "utf8"));

const matches = samples.map(([extension, text]) => {
  const file = ts.createSourceFile("unit." + extension, text, ts.ScriptTarget.Latest);
  if (file.parseDiagnostics.length) return null;
  const found = new Set();
  function visit(node) {
    let spec;
    if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) spec = node.moduleSpecifier;
    else if (ts.isExternalModuleReference(node)) spec = node.expression;
    else if (ts.isImportTypeNode(node)) spec = node.argument.literal;
    else if (ts.isCallExpression(node) && (
      node.expression.kind === ts.SyntaxKind.ImportKeyword ||
      (ts.isIdentifier(node.expression) && node.expression.text === "require")
    )) spec = node.arguments[0];
    if (spec && ts.isStringLiteralLike(spec) && names.includes(spec.text)) found.add(spec.text);
    ts.forEachChild(node, visit);
  }
  visit(file);
  return [...found];
});
process.stdout.write(JSON.stringify({ version:ts.version, matches }));
