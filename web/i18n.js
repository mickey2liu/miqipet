// The interface's language in a page. A plain script at the end of <body>, after locales/*.js and before
// the page's module runs:
//   tr('…')          the text in the language in use; the Chinese in the code is the key (a text with no
//   tr('… {0}', v)   translation stays as it is), {0} {1}… take the values
//   i18n.lang        the language in use: the page's address says it (?lang=en; the app adds it), Chinese without
//   i18n.reload(l)   loads the page again in another language
// The page's own markup is translated here once: every text and every title / placeholder / aria-label /
// alt whose words are a key.
// A table is locales/<lang>.js, the same file the app reads (i18n.py); tools/check.py checks it is complete.
(() => {
  const tables = window.MIQIPET_LOCALES || {};
  const asked = new URLSearchParams(location.search).get('lang');
  const lang = asked && tables[asked] ? asked : 'zh';
  const table = tables[lang] || {};
  const has = key => Object.prototype.hasOwnProperty.call(table, key);
  const plain = text => text.replace(/\s+/g, ' ').trim();

  window.tr = (text, ...values) => {
    const out = has(text) ? table[text] : text;
    return values.length ? out.replace(/\{(\d+)\}/g, (hole, i) => (i < values.length ? values[i] : hole)) : out;
  };
  window.i18n = {
    lang,
    reload(next) {
      if (next === lang) return;
      const url = new URL(location.href);
      url.searchParams.set('lang', next);
      location.replace(url);
    },
  };
  if (lang === 'zh') return;

  document.documentElement.lang = lang;
  if (has(document.title)) document.title = table[document.title];
  const roots = [document, ...[...document.querySelectorAll('template')].map(el => el.content)];   // a template's content is a tree of its own
  for (const root of roots) {
    const walker = document.createTreeWalker(root === document ? document.body : root, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const key = plain(node.nodeValue);
      if (key && has(key)) node.nodeValue = node.nodeValue.replace(node.nodeValue.trim(), () => table[key]);
    }
    for (const attr of ['title', 'placeholder', 'aria-label', 'alt']) {
      for (const el of root.querySelectorAll(`[${attr}]`)) {
        const key = plain(el.getAttribute(attr));
        if (has(key)) el.setAttribute(attr, table[key]);
      }
    }
  }
})();
