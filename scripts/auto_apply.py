import os, json, re, subprocess, zipfile, urllib.request
from xml.etree import ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed

def main():
    dp = os.environ["DRIVE_PATH"].strip().lstrip("/")
    if not dp.startswith("openwebui/"):
        dp = "openwebui/results/" + dp
    cj = os.environ["COMMENTS_JSON"].strip().lstrip("/")
    if not cj.startswith("openwebui/"):
        cj = "openwebui/results/" + cj

    subprocess.run(["rclone", "copyto", f"gdrive1:{dp}", "/tmp/in.docx", "--checksum"], check=True)
    subprocess.run(["rclone", "copyto", f"gdrive1:{cj}", "/tmp/comments.json", "--checksum"], check=True)

    data = json.load(open("/tmp/comments.json", encoding="utf-8"))
    comments = data.get("comments", [])
    # فیلتر: فقط کامنت‌های غیرخالی
    comments = [c for c in comments if c.get("text")]
    print(f"Loaded {len(comments)} non-empty comments")

    keys = [k.strip() for k in os.environ.get("GEMINI_KEYS", "").splitlines() if k.strip()]
    if not keys:
        raise SystemExit("GEMINI_API_KEYS empty")
    model = os.environ.get("MODEL", "gemini-3.8-flash")

    def ask_llm(prompt, key_index):
        key = keys[key_index % len(keys)]
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
        body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode()
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                d = json.loads(r.read().decode())
            return d["candidates"][0]["content"]["parts"][0]["text"]
        except Exception as e:
            print("LLM key failed:", str(e)[:120])
            return ""

    def process_comment(c, idx):
        prompt = "تو یک ویراستار متون علمی هستی. کامنت داور:\n"
        prompt += "Comment: " + str(c.get("text", "")) + "\n"
        prompt += "Quoted text: " + str(c.get("quoted_text", ""))[:300] + "\n\n"
        prompt += "اگر یک جایگزینی متنی دقیق لازم است، فقط JSON:\n"
        prompt += '{"action":"replace","old":"...","new":"...","reason":"..."}\n'
        prompt += "اگر نه:\n"
        prompt += '{"action":"none","reason":"..."}\n'
        prompt += "فقط JSON."
        resp = ask_llm(prompt, idx)
        m = re.search(r'\{.*\}', resp, re.DOTALL)
        if not m:
            return None
        try:
            prop = json.loads(m.group(0))
        except Exception:
            return None
        prop["comment_id"] = c.get("id")
        return prop

    # موازی‌سازی: ۸ کامنت در یک زمان
    proposals = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futures = {ex.submit(process_comment, c, i): c for i, c in enumerate(comments)}
        for fut in as_completed(futures):
            try:
                r = fut.result()
                if r:
                    proposals.append(r)
            except Exception as e:
                print("err:", e)

    print(f"LLM proposed {len(proposals)} changes")

    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

    with zipfile.ZipFile("/tmp/in.docx") as zin:
        xml_bytes = zin.read("word/document.xml")
        root = ET.fromstring(xml_bytes)

        applied = 0
        for prop in proposals:
            if prop.get("action") != "replace":
                continue
            old = (prop.get("old") or "").strip()
            new = (prop.get("new") or "").strip()
            if not old or not new:
                continue
            for t in root.iter(W + "t"):
                if t.text and old in t.text:
                    t.text = t.text.replace(old, new)
                    applied += 1
                    break

        new_xml = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        with zipfile.ZipFile("work/out/revised-by-ai.docx", "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data2 = zin.read(item.filename)
                if item.filename == "word/document.xml":
                    data2 = new_xml
                zout.writestr(item, data2)

    json.dump({"proposals": proposals, "applied": applied},
              open("work/out/ai-changes.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"OK: applied={applied}")

if __name__ == "__main__":
    main()
