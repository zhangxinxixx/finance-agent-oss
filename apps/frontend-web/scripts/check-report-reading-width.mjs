import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const css = readFileSync(join(root, "src/styles/v338-components.css"), "utf8");
const prose = readFileSync(join(root, "src/styles/report-prose.css"), "utf8");
const detail = readFileSync(join(root, "src/pages/ReportDetailPage.tsx"), "utf8");

const deskStart = css.indexOf("/* Report reading desk");
const deskEnd = css.indexOf("TopicBrief", deskStart);
assert.ok(deskStart >= 0 && deskEnd > deskStart, "report reading desk styles stay in one block");
const desk = css.slice(deskStart, deskEnd);

function block(selector) {
  const pattern = new RegExp(`${selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*\\{([^}]*)\\}`);
  const match = desk.match(pattern);
  assert.ok(match, `missing ${selector}`);
  return match[1];
}

const layout = block(".v338-reader-layout");
assert.match(layout, /width:\s*100%/);
assert.match(layout, /max-width:\s*100%/);
assert.doesNotMatch(layout, /1306px/);
assert.doesNotMatch(desk, /max-width:\s*82ch/);
assert.doesNotMatch(desk, /max-width:\s*1306px/);

const article = block(".v338-reader-main .v338-prose,\n.v338-reader-main .v338-prose > *");
assert.match(article, /max-width:\s*none/);

assert.match(desk, /\.v338-reader-main \.report-table-scroll\s*\{[^}]*overflow-x:\s*auto/);
assert.match(desk, /\.v338-reader-main \.report-table-scroll,[\s\S]{0,180}max-width:\s*100%/);
const table = block(".v338-reader-main .report-table-scroll table");
assert.match(table, /width:\s*max-content/);
assert.match(table, /min-width:\s*100%/);

const frame = block(".v338-reader-html-frame");
assert.match(frame, /width:\s*100%/);
assert.match(frame, /max-width:\s*100%/);

assert.match(desk, /font:\s*400 15\.5px\/1\.85 var\(--font-report\)/);
assert.match(block(".v338-reader-title"), /font-size:\s*34px/);
assert.match(desk, /grid-template-columns:\s*minmax\(0,\s*1fr\)\s*minmax\(280px,\s*310px\)/);
assert.match(prose, /\.report-table-scroll\s*\{[^}]*overflow-x:\s*auto/s);

assert.match(detail, /className="v338-reader-layout"/);
assert.match(detail, /className="v338-reader-rail"/);
assert.match(detail, /className="v338-reader-main"/);
assert.doesNotMatch(detail, /zoom|缩放设置/);
