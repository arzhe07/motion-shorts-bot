import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict

from asset_loader import prepare_scene_assets

# Gunakan SDK modern google-genai
try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None


SYSTEM_PROMPT = """
Kamu adalah Visual Director untuk video pendek vertikal 9:16 (YouTube Shorts/TikTok/Reels).
Tugasmu mengubah topik menjadi JSON scene_plan dengan aturan:
1. Kembalikan HANYA JSON valid tanpa markdown backticks.
2. Buat 6 sampai 8 scenes dengan total durasi baca sekitar 45-55 detik.
3. Scene pertama (role: "hook") wajib memancing rasa penasaran ("Hah, masa sih...").
4. Scene terakhir (role: "payoff_cta") wajib menjawab janji hook dan menutup dengan pertanyaan komentar.
5. Gunakan character_pose HANYA dari: ["normal", "shocked", "pointing", "thinking", "smiling"].
6. Gunakan camera_motion HANYA dari: ["zoom_in_fast", "zoom_in_slow", "zoom_out_slow", "pan_up_slow"].
7. Setiap bg_prompt ditulis dalam bahasa Inggris, gaya ilustrasi minimalis, rasio 9:16, dan WAJIB diakhiri "no text".
8. Selalu isi bg_fallback_gradient dengan 2 warna hex gelap yang sesuai mood cerita.
"""


def build_offline_fallback(topic: str, mode: str) -> Dict[str, Any]:
    """Scene plan darurat jika Gemini API gagal terus (503/429)."""
    return {
        "meta": {
            "title": topic,
            "topic": topic,
            "mode": mode,
            "aspect_ratio": "9:16",
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "voice": "id-ID-ArdiNeural",
            "bgm_mood": "mysterious_ambient",
            "bgm_volume": 0.12,
        },
        "global_style": {
            "font_family": "Montserrat-ExtraBold",
            "caption_primary_color": "#FFFFFF",
            "caption_highlight_color": "#FFD60A",
            "accent_color": "#FF595E",
            "default_bg_fallback": ["#0F172A", "#1E293B"],
        },
        "scenes": [
            {
                "scene_id": 1,
                "role": "hook",
                "narration": f"Hah, masa sih ada fakta menarik tentang {topic} yang jarang dibahas?",
                "visual": {
                    "bg_type": "gradient",
                    "bg_prompt": "",
                    "bg_fallback_gradient": ["#1A1025", "#2D1B4E"],
                    "camera_motion": "zoom_in_fast",
                    "character_pose": "shocked",
                    "character_position": "center_bottom",
                },
                "caption_style": {"emphasis_words": ["fakta menarik"]},
                "transition_out": "fade",
            },
            {
                "scene_id": 2,
                "role": "payoff_cta",
                "narration": f"Intinya, {topic} punya sisi mengejutkan yang bikin kita mikir ulang. Menurutmu gimana? Tulis di komentar!",
                "visual": {
                    "bg_type": "gradient",
                    "bg_prompt": "",
                    "bg_fallback_gradient": ["#0F2027", "#203A43"],
                    "camera_motion": "zoom_out_slow",
                    "character_pose": "smiling",
                    "character_position": "center_bottom",
                },
                "caption_style": {"emphasis_words": ["komentar"]},
                "transition_out": "none",
            },
        ],
    }


def is_retryable_error(exc: Exception) -> bool:
    """Deteksi error sementara seperti 503, 429, overload, atau timeout."""
    msg = str(exc).upper()
    keywords = ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "TIMEOUT", "OVERLOADED")
    return any(k in msg for k in keywords)


def generate_scene_plan_with_retry(
    topic: str,
    mode: str,
    max_retries: int = 3,
    base_delay: int = 4,
) -> Dict[str, Any]:
    """Panggil Gemini API untuk membuat scene_plan JSON dengan retry & backoff."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()

    if not api_key or genai is None:
        print("[WARN] GEMINI_API_KEY kosong atau google-genai belum terpasang. Pakai fallback offline.")
        return build_offline_fallback(topic, mode)

    client = genai.Client(api_key=api_key)
    user_prompt = f"Mode: {mode}\nTopik: {topic}\nBuatkan JSON scene_plan lengkap sekarang."

    for attempt in range(1, max_retries + 1):
        try:
            print(f"[INFO] Memanggil Gemini ({model_name}) percobaan {attempt}/{max_retries}...")
            response = client.models.generate_content(
                model=model_name,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    response_mime_type="application/json",
                    temperature=0.7,
                ),
            )
            raw_text = (response.text or "").strip()
            data = json.loads(raw_text)
            if "scenes" not in data or not isinstance(data["scenes"], list):
                raise ValueError("Struktur JSON tidak memiliki list 'scenes'.")
            return data

        except Exception as exc:
            print(f"[WARN] Percobaan {attempt} gagal: {exc}")
            if attempt < max_retries and is_retryable_error(exc):
                sleep_sec = base_delay * (2 ** (attempt - 1))
                print(f"[INFO] Menunggu {sleep_sec} detik sebelum retry...")
                time.sleep(sleep_sec)
            else:
                break

    print("[WARN] Semua percobaan Gemini gagal. Menggunakan fallback offline.")
    return build_offline_fallback(topic, mode)


def main() -> int:
    parser = argparse.ArgumentParser(description="Runner satu kali untuk motion-shorts-bot")
    parser.add_argument("--mode", default="buat", help="Mode perintah: buat / kutipan / auto")
    parser.add_argument("--topic", required=True, help="Topik video pendek 9:16")
    parser.add_argument("--plan-out", default="scene_plan.json", help="Path output JSON scene plan")
    parser.add_argument("--temp-dir", default="temp", help="Folder sementara aset media")
    args = parser.parse_args()

    print(f"[START] mode={args.mode} | topic={args.topic}")

    # 1. Buat scene_plan.json lewat Gemini API (dengan retry 503/429)
    scene_plan = generate_scene_plan_with_retry(topic=args.topic, mode=args.mode)
    plan_path = Path(args.plan_out)
    plan_path.write_text(json.dumps(scene_plan, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[INFO] Scene plan tersimpan di {plan_path}")

    # 2. Siapkan aset background (otomatis fallback gradien jika download gagal)
    prepared_scenes = prepare_scene_assets(
        scene_plan_path=str(plan_path),
        output_dir=args.temp_dir,
    )
    print(f"[INFO] Berhasil menyiapkan {len(prepared_scenes)} aset scene di '{args.temp_dir}/'")

    # 3. Sambungkan ke pipeline_media.py (jika sudah tersedia)
    try:
        from pipeline_media import render_video_job

        print("[INFO] Menjalankan render_video_job...")
        output_video = render_video_job(
            scene_plan=scene_plan,
            scenes=prepared_scenes,
            output_dir="output",
        )
        print(f"[DONE] Video berhasil dirender: {output_video}")
    except ImportError:
        print("[INFO] Modul pipeline_media.render_video_job belum ditemukan; berhenti di tahap persiapan aset.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
