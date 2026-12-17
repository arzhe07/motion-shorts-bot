import json
import urllib.parse
from pathlib import Path
from typing import Tuple

import requests
from PIL import Image, ImageDraw

# Kompatibel untuk Pillow 10+ dan versi lama
RESAMPLE_MODE = getattr(Image, "Resampling", Image).LANCZOS


def hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    """Ubah kode warna hex (#RRGGBB) menjadi tuple RGB."""
    hex_color = hex_color.lstrip("#")
    if len(hex_color) != 6:
        return (15, 23, 42)  # fallback slate gelap
    return tuple(int(hex_color[i : i + 2], 16) for i in (0, 2, 4))


def create_vertical_gradient(
    width: int,
    height: int,
    top_hex: str,
    bottom_hex: str,
    output_path: Path,
) -> Path:
    """Buat gambar gradien vertikal mulus dan simpan sebagai PNG."""
    top_rgb = hex_to_rgb(top_hex)
    bottom_rgb = hex_to_rgb(bottom_hex)

    img = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(img)

    for y in range(height):
        ratio = y / max(height - 1, 1)
        r = int(top_rgb[0] + (bottom_rgb[0] - top_rgb[0]) * ratio)
        g = int(top_rgb[1] + (bottom_rgb[1] - top_rgb[1]) * ratio)
        b = int(top_rgb[2] + (bottom_rgb[2] - top_rgb[2]) * ratio)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path, format="PNG")
    return output_path


def fit_to_canvas(image_path: Path, width: int, height: int) -> Path:
    """Resize dan center-crop gambar agar pas ke rasio 9:16 tanpa penyok."""
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        src_w, src_h = img.size
        target_ratio = width / height
        src_ratio = src_w / src_h

        if src_ratio > target_ratio:
            new_h = height
            new_w = int(height * src_ratio)
        else:
            new_w = width
            new_h = int(width / src_ratio)

        img = img.resize((new_w, new_h), RESAMPLE_MODE)
        left = (new_w - width) // 2
        top = (new_h - height) // 2
        img = img.crop((left, top, left + width, top + height))
        img.save(image_path, format="PNG")

    return image_path


def download_pollinations_image(
    prompt: str,
    width: int,
    height: int,
    output_path: Path,
    timeout: int = 20,
) -> bool:
    """Coba unduh gambar dari Pollinations.ai. Return True jika sukses dan valid."""
    encoded_prompt = urllib.parse.quote(prompt)
    url = (
        f"https://image.pollinations.ai/prompt/{encoded_prompt}"
        f"?width={width}&height={height}&nologo=true"
    )
    headers = {"User-Agent": "Mozilla/5.0"}

    try:
        resp = requests.get(url, headers=headers, timeout=timeout)
        if resp.status_code == 200 and len(resp.content) > 5_000:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_bytes(resp.content)
            fit_to_canvas(output_path, width, height)
            return True
    except Exception as exc:
        print(f"[WARN] Download gagal ({exc}), beralih ke fallback gradien.")

    return False


def prepare_scene_assets(
    scene_plan_path: str = "scene_plan.json",
    output_dir: str = "temp",
) -> list[dict]:
    """
    Baca scene_plan.json, siapkan gambar background untuk tiap scene
    (dengan fallback gradien otomatis), lalu kembalikan list scene siap render.
    """
    plan_file = Path(scene_plan_path)
    if not plan_file.exists():
        raise FileNotFoundError(f"File tidak ditemukan: {scene_plan_path}")

    with plan_file.open("r", encoding="utf-8") as f:
        plan = json.load(f)

    meta = plan.get("meta", {})
    width = int(meta.get("width", 1080))
    height = int(meta.get("height", 1920))

    default_fallback = plan.get("global_style", {}).get(
        "default_bg_fallback", ["#0F172A", "#1E293B"]
    )

    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    prepared_scenes = []
    for idx, scene in enumerate(plan.get("scenes", [])):
        visual = scene.get("visual", {})
        bg_path = out_path / f"img_{idx}.png"

        bg_prompt = visual.get("bg_prompt", "").strip()
        fallback_colors = visual.get("bg_fallback_gradient", default_fallback)
        top_hex = fallback_colors[0] if len(fallback_colors) > 0 else "#0F172A"
        bottom_hex = fallback_colors[1] if len(fallback_colors) > 1 else "#1E293B"

        downloaded = False
        if visual.get("bg_type") == "ai_image" and bg_prompt:
            downloaded = download_pollinations_image(
                prompt=bg_prompt,
                width=width,
                height=height,
                output_path=bg_path,
            )

        if not downloaded:
            create_vertical_gradient(
                width=width,
                height=height,
                top_hex=top_hex,
                bottom_hex=bottom_hex,
                output_path=bg_path,
            )
            print(f"[INFO] Scene {idx}: menggunakan fallback gradien {top_hex} -> {bottom_hex}")
        else:
            print(f"[INFO] Scene {idx}: gambar berhasil diunduh ke {bg_path}")

        scene_copy = dict(scene)
        scene_copy["resolved_bg_path"] = str(bg_path)
        prepared_scenes.append(scene_copy)

    return prepared_scenes


if __name__ == "__main__":
    hasil = prepare_scene_assets("scene_plan.json", output_dir="temp")
    print(f"Selesai menyiapkan {len(hasil)} aset scene.")
