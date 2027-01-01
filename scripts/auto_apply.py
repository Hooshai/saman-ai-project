import os, json, re, subprocess, zipfile, urllib.request, time
from xml.etree import ElementTree as ET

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
    comments = [c for c in data.get("comments", []) if c.get("text")]
    print(f"Loaded {len(comments)} non-empty comments")

    keys = [k.strip() for k in os.environ.get("GEMINI_KEYS", "").splitlines() if k.strip()]
    if not keys:
        raise SystemExit("GEMINI_API_KEYS empty")
    model = os.environ.get("MODEL", "gemini-3.8-flash")

    key_counter = [0]

    def next_key():
        k = keys[key_counter[0] % len(keys)]
        key_counter[0] += 1
        return k

    def ask_llm(prompt, max_retries=3):
        for attempt in range(max_retries):
            key = next_key()
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
            body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode()
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=90) as r:
                    d = json.loads(r.read().decode())
                return d["candidates"][0]["content"]["parts"][0]["text"]
            except Exception as e:
                msg = str(e)[:80]
                print(f"  attempt {attempt+1} failed: {msg}")
                if "429" in msg or "timed out" in msg.lower():
                    time.sleep(3 * (attempt + 1))
                    continue
                return ""
        return ""

    def process_comment(c):
        prompt = "تو یک ویراستار متون علمی هستی. کامنت داور:\n"
        prompt += "Comment: " + str(c.get("text", "")) + "\n"
        prompt += "Quoted text: " + str(c.get("quoted_text", ""))[:300] + "\n\n"
        prompt += "اگر یک جایگزینی متنی دقیق لازم است، فقط JSON:\n"
        prompt += '{"action":"replace","old":"...","new":"...","reason":"..."}\n'
        prompt += "اگر نه:\n"
        prompt += '{"action":"none","reason":"..."}\n'
        prompt += "فقط JSON."
        resp = ask_llm(prompt)
        if not resp:
            return None
        # پیدا کردن JSON
        m = re.search(r'\{[^{}]*\}', resp, re.DOTALL)
        if not m:
            return None
        try:
            prop = json.loads(m.group(0))
        except Exception:
            return None
        prop["comment_id"] = c.get("id")
        return prop

    proposals = []
    for i, c in enumerate(comments):
        print(f"[{i+1}/{len(comments)}] comment {c.get('id')}")
        p = process_comment(c)
        if p:
            proposals.append(p)
        time.sleep(1.5)  # تأخیر بین درخواست‌ها

    print(f"LLM proposed {len(proposals)} changes")

    # اعمال replace در document.xml (جستجوی هوشمند)
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

    def normalize(s):
        # نرمال‌سازی: حذف همه کاراکترهای فاصله (فاصله، نیم‌فاصله، عربی، ...)
        s = re.sub(r'[\s\u200c\u200d\u200e\u200f\u00a0]+', '', s)
        return s

    with zipfile.ZipFile("/tmp/in.docx") as zin:
        xml_bytes = zin.read("word/document.xml")
        root = ET.fromstring(xml_bytes)

        applied = 0
        for prop in proposals:
            if prop.get("action") != "replace":
                continue
            old = normalize(prop.get("old") or "")
            new = (prop.get("new") or "").strip()
            if not old or not new:
                continue
            # اول: جستجوی مستقیم در w:t
            found = False
            for t in root.iter(W + "t"):
                if t.text and old in t.text:
                    t.text = t.text.replace(old, new)
                    applied += 1
                    found = True
                    break
            if found:
                continue
            # دوم: جستجوی نرمال‌شده در همه w:tهای یک پاراگراف
            for p in root.iter(W + "p"):
                ts = list(p.iter(W + "t"))
                if not ts:
                    continue
                full = "".join(t.text or "" for t in ts)
                if old in full:
                    # جایگزینی در اولین t و پاک کردن بقیه
                    new_full = full.replace(old, new, 1)
                    ts[0].text = new_full
                    for t in ts[1:]:
                        t.text = ""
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
