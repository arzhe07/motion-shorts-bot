import asyncio
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, List

import edge_tts
from faster_whisper import WhisperModel


async def _generate_tts(text: str, voice: str, output_mp3: Path) -> None:
    """Buat file audio narasi menggunakan Edge-TTS."""
    communicate = edge_tts.Communicate(text=text, voice=voice)
    await communicate.save(str(output_mp3))


def get_audio_duration(audio_path: Path) -> float:
    """Ambil durasi file audio dalam detik menggunakan ffprobe."""
    cmd = [
        "ffprobe",
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(audio_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return float(result.stdout.strip())


def format_ass_time(seconds: float) -> str:
    """Ubah detik float ke format waktu ASS (H:MM:SS.cc)."""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    cs = int(round((seconds - int(seconds)) * 100))
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def build_ass_subtitles(audio_path: Path, ass_path: Path) -> Path:
    """Transkripsi audio per kata dengan Faster-Whisper lalu simpan sebagai ASS karaoke."""
    model = WhisperModel("base", device="cpu", compute_type="int8")
    segments, _ = model.transcribe(str(audio_path), word_timestamps=True, language="id")

    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,DejaVu Sans,78,&H0000D6FF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,5,2,2,80,80,420,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]

    for seg in segments:
        words = list(seg.words or [])
        if not words:
            start = format_ass_time(seg.start)
            end = format_ass_time(seg.end)
            text = seg.text.strip().upper()
            lines.append(f"Dialogue: 0,{start},{end},Default,,0,0,0,,{text}\n")
            continue

        # Kelompokkan per 4 kata agar rapi di layar 9:16
        chunk_size = 4
        for i in range(0, len(words), chunk_size):
            chunk = words[i : i + chunk_size]
            start_t = format_ass_time(chunk[0].start)
            end_t = format_ass_time(chunk[-1].end)

            karaoke_parts = []
            for w in chunk:
                dur_cs = max(int(round((w.end - w.start) * 100)), 10)
                clean_word = w.word.strip().upper()
                karaoke_parts.append(f"{{\\k{dur_cs}}}{clean_word}")

            dialogue_text = " ".join(karaoke_parts)
            lines.append(f"Dialogue: 0,{start_t},{end_t},Default,,0,0,0,,{dialogue_text}\n")

    ass_path.parent.mkdir(parents=True, exist_ok=True)
    ass_path.write_text("".join(lines), encoding="utf-8")
    return ass_path


def generate_ambient_bgm(duration: float, output_path: Path) -> Path:
    """Buat BGM ambient lembut bebas hak cipta dengan FFmpeg jika belum tersedia."""
    if output_path.exists() and output_path.stat().st_size > 10_000:
        return output_path

    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi",
        "-i", f"aevalsrc=0.04*sin(2*PI*110*t)+0.03*sin(2*PI*165*t)+0.02*sin(2*PI*220*t):d={duration}",
        "-af", "lowpass=f=450,afade=t=in:st=0:d=2,afade=t=out:st=" + str(max(duration - 2, 0)) + ":d=2",
        "-c:a", "libmp3lame",
        "-q:a", "4",
        str(output_path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return output_path


def render_video_job(
    scene_plan: Dict[str, Any],
    scenes: List[Dict[str, Any]],
    output_dir: str = "output",
) -> str:
    """
    Gabungkan gambar background tiap scene, narasi Edge-TTS, subtitle ASS Faster-Whisper,
    dan BGM ambient menjadi satu file MP4 9:16 menggunakan FFmpeg.
    """
    temp_dir = Path("temp")
    temp_dir.mkdir(parents=True, exist_ok=True)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    meta = scene_plan.get("meta", {})
    voice = meta.get("voice", "id-ID-ArdiNeural")
    bgm_volume = float(meta.get("bgm_volume", 0.12))

    # 1. Gabungkan narasi semua scene & buat TTS
    full_narration = " ".join(
        s.get("narration", "").strip() for s in scenes if s.get("narration", "").strip()
    )
    if not full_narration:
        raise ValueError("Tidak ada teks narasi di dalam scene_plan.json.")

    voice_mp3 = temp_dir / "voice.mp3"
    print(f"[INFO] Membuat voice-over dengan Edge-TTS ({voice})...")
    asyncio.run(_generate_tts(full_narration, voice, voice_mp3))

    total_duration = get_audio_duration(voice_mp3)
    print(f"[INFO] Durasi audio narasi: {total_duration:.2f} detik")

    # 2. Buat subtitle karaoke ASS dengan Faster-Whisper
    ass_path = temp_dir / "captions.ass"
    print("[INFO] Membuat subtitle per kata dengan Faster-Whisper...")
    build_ass_subtitles(voice_mp3, ass_path)

    # 3. Siapkan BGM ambient otomatis
    bgm_mp3 = temp_dir / "bgm.mp3"
    generate_ambient_bgm(total_duration + 1.0, bgm_mp3)

    # 4. Buat daftar concat gambar background per scene (durasi dibagi merata sesuai panjang teks)
    total_chars = max(sum(len(s.get("narration", "")) for s in scenes), 1)
    concat_file = temp_dir / "images_concat.txt"
    concat_lines = []
    last_img_path = None

    for scene in scenes:
        bg_path = Path(scene["resolved_bg_path"]).resolve()
        last_img_path = bg_path
        weight = max(len(scene.get("narration", "")), 10) / total_chars
        scene_dur = max(total_duration * weight, 1.5)
        concat_lines.append(f"file '{bg_path}'\n")
        concat_lines.append(f"duration {scene_dur:.3f}\n")

    if last_img_path is not None:
        concat_lines.append(f"file '{last_img_path}'\n")
    concat_file.write_text("".join(concat_lines), encoding="utf-8")

    # 5. Render video akhir dengan FFmpeg (preset veryfast & crf 23 agar cepat di GitHub Actions)
    output_mp4 = out_dir / "shorts_final.mp4"
    ass_escaped = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")

    filter_complex = (
        f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
        f"crop=1080:1920,subtitles='{ass_escaped}'[v];"
        f"[2:a]volume={bgm_volume}[bgm];"
        f"[1:a][bgm]amix=inputs=2:duration=first:dropout_transition=2[a]"
    )

    cmd = [
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0", "-i", str(concat_file),
        "-i", str(voice_mp3),
        "-i", str(bgm_mp3),
        "-filter_complex", filter_complex,
        "-map", "[v]",
        "-map", "[a]",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "23",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-shortest",
        str(output_mp4),
    ]

    print("[INFO] Menjalankan FFmpeg render akhir...")
    subprocess.run(cmd, check=True)
    print(f"[DONE] Video tersimpan di {output_mp4}")
    return str(output_mp4)
