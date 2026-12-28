"""Generate static documentation previews from actual code and fictional data.
The HTML snapshots are read-only, not a substitute for a running app.
"""
from pathlib import Path
import tempfile,re
from enquiryrelay import core,web

def static(page):
    css=(web.ROOT/"style.css").read_text()
    page=page.replace('<link rel="stylesheet" href="/style.css">',"<style>"+css+"</style>")
    page=re.sub(r'href="/[^"]*"', 'href="#preview"',page)
    page=re.sub(r'<form [^>]*>', '<div class="stack">',page).replace("</form>","</div>")
    page=page.replace("<button ","<button disabled ").replace("<input ","<input disabled ").replace("<textarea ","<textarea disabled ")
    return page.replace("<main class=\"shell\">",'<main class="shell" id="preview"><p class="notice static">Static documentation snapshot from the actual local UI and fictional data. Run EnquiryRelay to interact.</p>')
def svg(d):
    counts=d["counts"]
    steps=[("01", "CAPTURE", "Validate &amp; deduplicate"),("02","REVIEW","Human approves exact draft"),("03","PREPARE","Durable local outbox"),("04","FOLLOW THROUGH","Manual-send record + reminder")]
    a=['<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="740" viewBox="0 0 1440 740">','<rect width="1440" height="740" fill="#edf3f4"/>','<rect x="35" y="35" width="1370" height="670" rx="28" fill="#ffffff"/>','<rect x="58" y="57" width="1324" height="230" rx="20" fill="#123d3c"/>',
       '<text x="96" y="111" fill="#9de7ca" font-size="21" font-weight="700" letter-spacing="3">ENQUIRYRELAY  /  LOCAL INQUIRY DESK</text>','<text x="96" y="183" fill="#ffffff" font-size="52" font-weight="750">Less chasing. More follow-through.</text>','<text x="96" y="235" fill="#c5dfd9" font-size="25">Zero accounts. Transparent rules. Exact human approval. No external sends.</text>']
    for i,(label,num,desc) in enumerate([("Review",counts["review"],"Draft needs a human"),("Blocked",counts["blocked"],"No permission / opt-out"),("Outbox",counts["outbox"],"Local drafts only"),("Total",d["total"],"Fictional inquiries")]):
        x=58+i*334;a += [f'<rect x="{x}" y="314" width="316" height="128" rx="14" fill="#f0f7f6" stroke="#d4e6e3"/>',f'<text x="{x+20}" y="346" font-size="18" fill="#426467" font-weight="650">{label}</text>',f'<text x="{x+20}" y="395" font-size="48" fill="#15313a" font-weight="750">{num}</text>',f'<text x="{x+20}" y="422" font-size="16" fill="#426467">{desc}</text>']
    for i,(num,label,desc) in enumerate(steps):
        x=58+i*334;a += [f'<rect x="{x}" y="473" width="316" height="151" rx="14" fill="#123d3c"/>',f'<text x="{x+20}" y="510" font-size="21" fill="#9de7ca" font-weight="700">{num}</text>',f'<text x="{x+20}" y="550" font-size="18" fill="#fff" font-weight="700">{label}</text>',f'<text x="{x+20}" y="580" font-size="15" fill="#d5ebe4">{desc}</text>']
    a.append('<text x="58" y="664" font-size="18" fill="#506b70">Workflow illustration · counts calculated from the supplied synthetic sample · not a screenshot</text></svg>')
    return "".join(a).replace("<svg ","<svg font-family=\"DejaVu Sans, sans-serif\" ")
def run():
    with tempfile.TemporaryDirectory() as temp:
        c=core.db_open(Path(temp)/"doc.db")
        try:
            core.import_csv(c,web.SAMPLE.read_text(encoding="utf-8"))
            out=Path("docs");out.mkdir(exist_ok=True)
            (out/"overview.html").write_text(static(web.dashboard(c,"preview",None,"")),encoding="utf-8")
            (out/"review.html").write_text(static(web.lead_page(c,"preview",1,"")),encoding="utf-8")
            (out/"workflow.svg").write_text(svg(core.digest(c)),encoding="utf-8")
        finally:c.close()
if __name__=="__main__":run()
