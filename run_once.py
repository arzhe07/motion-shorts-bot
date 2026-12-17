import os, json, re, time, asyncio, subprocess, requests
from google import genai
import edge_tts
from playwright.async_api import async_playwright

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
TOPIC = os.environ["TOPIC"]
CHAT_ID = os.environ["CHAT_ID"]

client = genai.Client(api_key=GEMINI_API_KEY)
FALLBACK_MODELS = ["gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-2.0-flash"]

def normalize_tts(text: str) -> str:
    clean = re.sub(r"[*_`#]", "", text).strip()
    for pat, rep in {
        r"\bAI\b": "E Ai", r"\bCanva\b": "Kanva", r"\bCapCut\b": "Kapkat",
        r"\bYouTube\b": "Yutub", r"\bTikTok\b": "Tik Tok", r"\bHP\b": "Hape"
    }.items():
        clean = re.sub(pat, rep, clean, flags=re.IGNORECASE)
    return clean

def ask_json(prompt: str) -> dict:
    last_err = None
    for m in FALLBACK_MODELS:
        for _ in range(2):
            try:
                r = client.models.generate_content(
                    model=m, contents=prompt,
                    config={"response_mime_type": "application/json", "temperature": 0.75}
                )
                return json.loads(r.text.strip())
            except Exception as e:
                last_err = e
                time.sleep(2)
    raise RuntimeError(f"Gemini error: {last_err}")

async def make_tts(text: str, out_path: str, voice: str = "id-ID-ArdiNeural"):
    comm = edge_tts.Communicate(normalize_tts(text), voice, rate="+8%", pitch="+0Hz")
    await comm.save(out_path)

def get_dur(path: str) -> float:
    return float(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", path
    ]).decode().strip())

async def record_html(html_path: str, total_dur: float, out_dir: str) -> str:
    os.makedirs(out_dir, exist_ok=True)
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        ctx = await browser.new_context(
            viewport={"width": 1080, "height": 1920},
            record_video_dir=out_dir,
            record_video_size={"width": 1080, "height": 1920}
        )
        page = await ctx.new_page()
        await page.goto(f"file://{os.path.abspath(html_path)}")
        await asyncio.sleep(total_dur + 0.6)
        v_path = await page.video.path()
        await ctx.close()
        await browser.close()
        return v_path

def send_telegram_video(mp4_path: str, caption: str):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendVideo"
    with open(mp4_path, "rb") as f:
        requests.post(url, data={"chat_id": CHAT_ID, "caption": caption}, files={"video": f}, timeout=120)

async def main():
    prompt = f"""Buat JSON video storytelling vertikal 40-55 detik tentang: "{TOPIC}".
Gaya bahasa mengalir, santai, tajam, dan tuntas tanpa menggantung.
Jumlah adegan bebas sesuai kebutuhan cerita (disarankan 5-8 adegan).
Untuk setiap adegan, pilih `type` dari komponen UI yang sudah ada:
"stat" | "compare" | "terminal" | "meter" | "checklist" | "quote"

Kembalikan JSON persis format:
{{
  "voice": "id-ID-ArdiNeural",
  "scenes": [
    {{
      "tag": "BABAK 1 • HOOK",
      "headline": "Kalimat pendek maks 6 kata",
      "highlight": "1-2 kata dari headline",
      "type": "stat",
      "stat_value": "80%",
      "card_title": "Judul Kartu",
      "items": ["Poin 1", "Poin 2", "Poin 3"],
      "narration": "Kalimat narasi mengalir untuk adegan ini."
    }}
  ]
}}"""

    data = ask_json(prompt)
    scenes = data["scenes"]
    voice = data.get("voice", "id-ID-ArdiNeural")

    os.makedirs("temp", exist_ok=True)
    audio_files, durs = [], []
    for i, sc in enumerate(scenes):
        af = f"temp/a_{i}.mp3"
        await make_tts(sc["narration"], af, voice)
        audio_files.append(af)
        d = get_dur(af)
        durs.append(d)
        sc["dur"] = round(d, 3)

    with open("temp/concat.txt", "w") as f:
        for af in audio_files:
            f.write(f"file '{os.path.abspath(af)}'\n")
    merged_audio = "temp/full_audio.mp3"
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "temp/concat.txt",
        "-c", "copy", merged_audio
    ], check=True)

    with open("template.html", "r", encoding="utf-8") as f:
        tpl = f.read()
    html_out = "temp/render.html"
    with open(html_out, "w", encoding="utf-8") as f:
        f.write(tpl.replace("__SCENES_JSON__", json.dumps(scenes, ensure_ascii=False)))

    total_dur = sum(durs)
    webm_path = await record_html(html_out, total_dur, "temp/webm")

    final_mp4 = "temp/output.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-i", webm_path, "-i", merged_audio,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-c:a", "aac", "-b:a", "128k", "-pix_fmt", "yuv420p",
        "-shortest", final_mp4
    ], check=True)

    send_telegram_video(final_mp4, f"Selesai! {TOPIC}\n({len(scenes)} adegan | {total_dur:.1f}s)")

if __name__ == "__main__":
    asyncio.run(main())
