"""Add translation disclosure to the existing A5 page without editing its template."""
import json


def extend_page(html, bundle):
    payload = json.dumps(bundle, ensure_ascii=True, separators=(',', ':'))
    payload = payload.replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    start_tag = '<script id="bundle-data" type="application/json">'
    start = html.index(start_tag) + len(start_tag)
    end = html.index('</script>', start)
    html = html[:start] + payload + html[end:]
    original_block = '''    if (it.question_original) {
      qcard.appendChild(h("div", { "class": "qorig" }, [h("div", { "class": "muted", text: "Original question (" + it.question_original.lang + ")" }), h("div", { text: it.question_original.text })]));
    }'''
    disclosure = '''    if (it.translated) {
      qcard.appendChild(h("span", { "class": "translated-tag", text: "translated" }));
      var originals = h("details", { "class": "translation-originals" });
      originals.appendChild(h("summary", { text: "Show original text (" + it.translation.language + ")" }));
      var names = {question_en: "Question", briefing: "Context and held sources", "answer_key.text": "Answer key", "system_answer.text": "System answer"};
      Object.keys(it.translation.original).forEach(function (field) {
        originals.appendChild(h("h3", { text: names[field] || field }));
        originals.appendChild(h("div", { "class": "original-text", text: it.translation.original[field] }));
      });
      qcard.appendChild(originals);
    } else if (it.question_original) {
      qcard.appendChild(h("details", null, [h("summary", {text: "Show original text"}), h("div", {text: it.question_original.text})]));
    }'''
    if html.count(original_block) != 1:
        raise ValueError('A5 page translation hook changed; refusing an undisclosed rendering')
    html = html.replace(original_block, disclosure)
    return html.replace('</style>', '.translated-tag { display:inline-block; padding:3px 9px; border-radius:5px; background:#fff0bd; color:#513a00; font-weight:700; }\n.translation-originals { margin:12px 0; } .translation-originals summary { cursor:pointer; } .original-text { white-space:pre-wrap; }\n</style>', 1)
