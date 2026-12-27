/** Names for data tables. A screen reader lists the tables of a page by name, and announces the scrolling box around a
 *  table when it takes keyboard focus. The name is the nearest heading above the table in the same card or section: the
 *  title a sighted reader sees. A table with a <caption> or a name of its own is left alone. */
const BOX = 'section, article, .card, details, main, body';
let seq = 0;

function headingFor(table: Element): Element | null {
  for (let box = table.closest(BOX); box; box = box.parentElement?.closest(BOX) ?? null) {
    const above = Array.from(box.querySelectorAll('h1, h2, h3, h4, summary')).filter((h) =>
      h.closest(BOX) === box && h.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING);   // not the title of another box inside this one
    if (above.length) return above[above.length - 1];
  }
  return null;
}

/** Named by its author, or by this file through a heading that is still on the page. */
function isNamed(el: Element): boolean {
  if (el.hasAttribute('aria-label')) return true;
  const ids = el.getAttribute('aria-labelledby');
  return !!ids && ids.split(' ').some((id) => document.getElementById(id));
}

function idOf(el: Element): string {
  if (!el.id) {
    do seq += 1; while (document.getElementById('tbl-h-' + seq));
    el.id = 'tbl-h-' + seq;
  }
  return el.id;
}

export function nameTables(root: ParentNode): void {
  for (const table of Array.from(root.querySelectorAll('table.data'))) {
    const wrap = table.closest('.tablewrap');
    const caption = table.querySelector(':scope > caption');
    const nameTable = !caption && !isNamed(table);
    const nameWrap = !!wrap && !isNamed(wrap);
    if (!nameTable && !nameWrap) continue;
    const label = caption ?? headingFor(table);
    if (!label) continue;
    if (nameTable) table.setAttribute('aria-labelledby', idOf(label));
    if (nameWrap) { wrap.setAttribute('role', 'region'); wrap.setAttribute('aria-labelledby', idOf(label)); }
  }
}

/** Names the tables under `root` now, and again whenever the page adds or replaces something. Returns a function that stops it. */
export function watchTables(root: Element): () => void {
  nameTables(root);
  const obs = new MutationObserver(() => nameTables(root));
  obs.observe(root, { childList: true, subtree: true });
  return () => obs.disconnect();
}
