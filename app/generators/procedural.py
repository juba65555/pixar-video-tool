"""Procedural CPU fallback generator.

Always works with zero GPU. Renders a real MP4 animation with PIL frames
piped to ffmpeg: warm Pixar-inspired 3D-cartoon look — rounded shapes,
soft gradient lighting, a cute character-like figure with big eyes, smooth
squash-and-stretch motion, and a scene chosen from prompt keywords.

This is honestly labelled as the CPU fallback. It is NOT Wan2.1 output
and does not claim literal Pixar quality.
"""
from __future__ import annotations

import io
import math
import random
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from .base import GenerationRequest, GenerationResult, GeneratorFailed

# Scene palettes: (sky_top, sky_bottom, ground, accent)
SCENES = {
    "beach": ((92, 184, 240), (196, 238, 255), (250, 224, 160), (255, 140, 90)),
    "ocean": ((64, 150, 220), (170, 225, 250), (90, 190, 220), (255, 180, 90)),
    "forest": ((120, 205, 170), (220, 248, 220), (95, 175, 105), (255, 170, 80)),
    "city": ((150, 160, 230), (255, 214, 190), (150, 150, 170), (255, 120, 120)),
    "space": ((18, 22, 62), (72, 52, 130), (52, 48, 96), (255, 210, 110)),
    "desert": ((255, 190, 110), (255, 236, 190), (242, 200, 130), (220, 110, 70)),
    "snow": ((170, 205, 240), (240, 248, 255), (245, 250, 255), (255, 130, 130)),
    "sunset": ((255, 140, 110), (255, 214, 160), (170, 120, 130), (255, 220, 130)),
    "meadow": ((110, 195, 245), (205, 242, 255), (130, 210, 130), (255, 150, 170)),
}

KEYWORDS = {
    "beach": ("beach", "sand", "shore", "شاطئ", "بحر"),
    "ocean": ("ocean", "sea", "underwater", "fish", "whale", "محيط", "سمكة"),
    "forest": ("forest", "tree", "jungle", "غابة", "شجرة"),
    "city": ("city", "street", "building", "town", "مدينة"),
    "space": ("space", "star", "planet", "moon", "rocket", "فضاء", "قمر", "نجمة"),
    "desert": ("desert", "dune", "camel", "صحراء", "جمل"),
    "snow": ("snow", "winter", "ice", "penguin", "ثلج", "شتاء"),
    "sunset": ("sunset", "evening", "dusk", "غروب"),
}


def pick_scene(prompt: str) -> str:
    low = prompt.lower()
    for scene, words in KEYWORDS.items():
        if any(w in low for w in words):
            return scene
    return "meadow"


def _lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _gradient(w, h, top, bottom):
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        d.line([(0, y), (w, y)], fill=_lerp(top, bottom, y / max(1, h - 1)))
    return img


def _soft_ellipse(draw, box, fill):
    draw.ellipse(box, fill=fill)


def render_frame(req: GenerationRequest, scene: str, t: float, rng: random.Random) -> Image.Image:
    """t in [0,1] progress through the clip."""
    w, h = req.width, req.height
    sky_top, sky_bot, ground, accent = SCENES[scene]
    img = _gradient(w, h, sky_top, sky_bot)
    d = ImageDraw.Draw(img, "RGBA")
    horizon = int(h * 0.72)

    # Sun / moon with soft glow
    sun_x = int(w * (0.78 - 0.08 * t))
    sun_y = int(h * (0.22 + 0.05 * math.sin(t * math.pi)))
    r = int(min(w, h) * 0.11)
    for i, alpha in enumerate((40, 70, 110)):
        rr = r + (3 - i) * 14
        d.ellipse([sun_x - rr, sun_y - rr, sun_x + rr, sun_y + rr], fill=(255, 226, 140, alpha))
    d.ellipse([sun_x - r, sun_y - r, sun_x + r, sun_y + r], fill=(255, 232, 160, 255))

    # Clouds (or stars in space) drifting
    cloud_rng = random.Random(req.seed)
    for _ in range(6):
        cx = (cloud_rng.uniform(0, 1) + t * cloud_rng.uniform(0.03, 0.08)) % 1.2 - 0.1
        cy = cloud_rng.uniform(0.06, 0.34)
        s = cloud_rng.uniform(0.5, 1.1) * min(w, h) * 0.09
        if scene == "space":
            for _ in range(14):
                sx, sy = cloud_rng.uniform(0, w), cloud_rng.uniform(0, horizon)
                tw = 120 + int(100 * math.sin(t * 12 + sx))
                d.ellipse([sx - 2, sy - 2, sx + 2, sy + 2], fill=(255, 255, 255, max(60, tw)))
        else:
            for dx, dy, rr in ((-s, 0, s * 0.7), (0, -s * 0.35, s), (s, 0, s * 0.75)):
                d.ellipse([cx * w + dx - rr, cy * h + dy - rr * 0.62,
                           cx * w + dx + rr, cy * h + dy + rr * 0.62], fill=(255, 255, 255, 215))

    # Rolling hills / ground
    for layer, (amp, col) in enumerate(((0.05, _lerp(ground, sky_bot, 0.45)), (0.03, ground))):
        pts = [(0, h)]
        for x in range(0, w + 16, 16):
            y = horizon + layer * int(h * 0.07) + math.sin(x / w * math.pi * (2 + layer) + layer) * h * amp
            pts.append((x, y))
        pts.append((w, h))
        d.polygon(pts, fill=col + (255,))

    # Scene props: trees / buildings / dunes silhouettes
    prop_rng = random.Random(req.seed + 7)
    for i in range(7):
        px = int((i + 0.5) / 7 * w + prop_rng.uniform(-18, 18))
        base = horizon + int(h * 0.06)
        if scene in ("forest", "meadow", "snow"):
            th = int(h * prop_rng.uniform(0.16, 0.26))
            d.rounded_rectangle([px - 5, base - th // 3, px + 5, base], 4, fill=(120, 82, 55, 255))
            for j in range(3):
                rr = int(th * (0.42 - j * 0.09))
                cy = base - th // 3 - j * int(th * 0.24)
                col = (70, 160, 95) if scene != "snow" else (90, 150, 140)
                d.ellipse([px - rr, cy - rr, px + rr, cy + rr], fill=col + (255,))
        elif scene == "city":
            bw, bh = int(w * 0.09), int(h * prop_rng.uniform(0.2, 0.38))
            d.rounded_rectangle([px - bw // 2, base - bh, px + bw // 2, base], 8,
                                fill=_lerp((110, 120, 170), accent, 0.15) + (255,))
            for wy in range(base - bh + 12, base - 14, 22):
                for wx in range(px - bw // 2 + 10, px + bw // 2 - 8, 18):
                    lit = (wx * 7 + wy * 13 + int(t * 4)) % 3 != 0
                    d.rounded_rectangle([wx, wy, wx + 9, wy + 12], 2,
                                        fill=(255, 226, 140, 255) if lit else (90, 100, 140, 255))
        elif scene in ("beach", "ocean"):
            wave = math.sin(t * math.pi * 4 + i) * 6
            d.arc([px - 34, base - 12 + wave, px + 34, base + 18 + wave], 180, 360,
                  fill=(255, 255, 255, 220), width=5)

    # --- Character: cute rounded figure, squash-and-stretch bounce, walks across ---
    cx = w * (0.18 + 0.56 * t)
    bounce = abs(math.sin(t * math.pi * 6))
    squash = 1.0 - 0.12 * math.sin(t * math.pi * 12)
    body_r = min(w, h) * 0.16
    ground_y = horizon + h * 0.17
    cy = ground_y - body_r * squash - bounce * h * 0.055
    # shadow
    sh_w = body_r * (1.15 - 0.35 * bounce)
    d.ellipse([cx - sh_w, ground_y - 8, cx + sh_w, ground_y + 10], fill=(0, 0, 0, 70))
    # feet
    step = math.sin(t * math.pi * 12) * body_r * 0.35
    for sgn in (-1, 1):
        fx = cx + sgn * body_r * 0.42 + (step if sgn > 0 else -step)
        d.ellipse([fx - body_r * 0.3, ground_y - body_r * 0.22, fx + body_r * 0.3, ground_y + 4],
                  fill=_lerp(accent, (0, 0, 0), 0.15) + (255,))
    # body with soft vertical shading (fake 3D lighting)
    bw2, bh2 = body_r * (2 - squash) * 0.92, body_r * squash * 1.12
    # Solid body + soft top-left highlight + bottom shade = fake 3D lighting
    d.ellipse([cx - bw2, cy - bh2, cx + bw2, cy + bh2], fill=accent + (255,))
    d.ellipse([cx - bw2 * 0.82, cy - bh2 * 0.95, cx + bw2 * 0.35, cy + bh2 * 0.25],
              fill=_lerp(accent, (255, 255, 255), 0.38) + (150,))
    d.ellipse([cx - bw2 * 0.9, cy + bh2 * 0.35, cx + bw2 * 0.9, cy + bh2 * 1.02],
              fill=_lerp(accent, (0, 0, 0), 0.18) + (90,))
    # belly
    d.ellipse([cx - bw2 * 0.55, cy - bh2 * 0.1, cx + bw2 * 0.55, cy + bh2 * 0.92],
              fill=(255, 246, 230, 235))
    # arms waving
    wave = math.sin(t * math.pi * 8) * 0.5
    for sgn in (-1, 1):
        ax = cx + sgn * bw2 * 1.05
        ay = cy - bh2 * (0.25 + (0.55 if sgn > 0 else 0.1) + wave * 0.3 * sgn)
        d.line([(cx + sgn * bw2 * 0.8, cy), (ax, ay)], fill=_lerp(accent, (0, 0, 0), 0.1) + (255,),
               width=max(6, int(body_r * 0.22)))
        d.ellipse([ax - body_r * 0.2, ay - body_r * 0.2, ax + body_r * 0.2, ay + body_r * 0.2],
                  fill=_lerp(accent, (255, 255, 255), 0.2) + (255,))
    # big Pixar-style eyes with highlights, blinking
    blink = 0.12 if (t * req.duration_seconds) % 1.6 > 1.48 else 1.0
    look = math.sin(t * math.pi * 2) * body_r * 0.08
    for sgn in (-1, 1):
        ex, ey = cx + sgn * bw2 * 0.38, cy - bh2 * 0.42
        er = body_r * 0.30
        d.ellipse([ex - er, ey - er * blink, ex + er, ey + er * blink], fill=(255, 255, 255, 255))
        if blink > 0.5:
            pr = er * 0.55
            d.ellipse([ex + look - pr, ey - pr, ex + look + pr, ey + pr], fill=(38, 32, 48, 255))
            d.ellipse([ex + look - pr * 0.35, ey - pr * 0.6, ex + look + pr * 0.25, ey],
                      fill=(255, 255, 255, 255))
    # cheeks + smile
    for sgn in (-1, 1):
        chx = cx + sgn * bw2 * 0.66
        d.ellipse([chx - body_r * 0.22, cy - bh2 * 0.12, chx + body_r * 0.22, cy + bh2 * 0.14],
                  fill=(255, 150, 150, 130))
    d.arc([cx - body_r * 0.42, cy - bh2 * 0.34, cx + body_r * 0.42, cy + bh2 * 0.3],
          15, 165, fill=(90, 45, 45, 255), width=max(3, int(body_r * 0.07)))
    # hair tuft
    for k in range(3):
        hx = cx + (k - 1) * body_r * 0.22
        d.arc([hx - body_r * 0.2, cy - bh2 * 1.28, hx + body_r * 0.2, cy - bh2 * 0.82],
              200, 340, fill=_lerp(accent, (0, 0, 0), 0.35) + (255,), width=max(3, int(body_r * 0.08)))

    # Sparkles
    spark = random.Random(req.seed + 99)
    for _ in range(16):
        sx, sy = spark.uniform(0, w), spark.uniform(0, horizon)
        a = int(90 + 120 * abs(math.sin(t * 9 + sx)))
        s = 4 + spark.uniform(0, 5)
        d.line([(sx - s, sy), (sx + s, sy)], fill=(255, 255, 220, a), width=2)
        d.line([(sx, sy - s), (sx, sy + s)], fill=(255, 255, 220, a), width=2)

    # Gentle vignette for cinematic feel
    vig = Image.new("L", (w, h), 0)
    vd = ImageDraw.Draw(vig)
    vd.ellipse([-w * 0.25, -h * 0.35, w * 1.25, h * 1.3], fill=255)
    vig = vig.filter(ImageFilter.GaussianBlur(60))
    black = Image.new("RGB", (w, h), (20, 16, 30))
    img = Image.composite(img, Image.blend(img, black, 0.35), vig)
    return img


def render_image_frame(source: Image.Image, req: GenerationRequest, t: float) -> Image.Image:
    """Animate a user image: Ken Burns zoom/pan + gentle bounce + sparkles.

    t in [0,1]. The source is cover-cropped to the output aspect, zoomed
    smoothly from 1.00x to 1.18x while panning, with a soft vertical bounce
    and twinkling sparkle overlay. Honestly a procedural animation of the
    supplied image, not AI motion synthesis.
    """
    w, h = req.width, req.height
    ease = t * t * (3 - 2 * t)  # smoothstep
    zoom = 1.0 + 0.18 * ease
    # Cover-crop window in source coordinates, shrinking as zoom increases
    scale = max(w / source.width, h / source.height)
    crop_w = min(source.width, w / (scale * zoom))
    crop_h = min(source.height, h / (scale * zoom))
    # Pan diagonally across the available slack
    slack_x = max(0.0, source.width - crop_w)
    slack_y = max(0.0, source.height - crop_h)
    bounce = math.sin(t * math.pi * 4) * min(10.0, slack_y * 0.25)
    left = slack_x * (0.25 + 0.5 * ease)
    top = min(max(slack_y * (0.35 + 0.3 * ease) + bounce, 0.0), slack_y)
    frame = source.crop((int(left), int(top), int(left + crop_w), int(top + crop_h)))
    frame = frame.resize((w, h), Image.LANCZOS)
    d = ImageDraw.Draw(frame, "RGBA")
    spark = random.Random(req.seed + 99)
    for _ in range(18):
        sx, sy = spark.uniform(0, w), spark.uniform(0, h)
        a = int(70 + 130 * abs(math.sin(t * 9 + sx * 0.05)))
        r = 3 + spark.uniform(0, 5)
        d.line([(sx - r, sy), (sx + r, sy)], fill=(255, 255, 220, a), width=2)
        d.line([(sx, sy - r), (sx, sy + r)], fill=(255, 255, 220, a), width=2)
    vig = Image.new("L", (w, h), 0)
    ImageDraw.Draw(vig).ellipse([-w * 0.25, -h * 0.35, w * 1.25, h * 1.3], fill=255)
    vig = vig.filter(ImageFilter.GaussianBlur(60))
    black = Image.new("RGB", (w, h), (20, 16, 30))
    return Image.composite(frame, Image.blend(frame, black, 0.30), vig)



def _ffmpeg_exe() -> str | None:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


class ProceduralGenerator:
    name = "procedural-cpu-fallback"
    label = "Procedural CPU fallback (Pixar-inspired 2.5D cartoon, always available)"

    def available(self) -> tuple[bool, str]:
        if _ffmpeg_exe() is None:
            return False, "ffmpeg not found"
        return True, "ready (CPU)"

    def generate(self, req: GenerationRequest, out_path: Path) -> GenerationResult:
        exe = _ffmpeg_exe()
        if exe is None:
            raise GeneratorFailed("ffmpeg is required for the procedural fallback but was not found")
        scene = pick_scene(req.prompt)
        source = None
        if req.image_bytes:
            try:
                source = Image.open(io.BytesIO(req.image_bytes)).convert("RGB")
                source.load()
            except Exception as exc:  # noqa: BLE001
                raise GeneratorFailed(f"could not decode input image: {exc}") from exc
        frames = max(1, int(req.duration_seconds * req.fps))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            exe, "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{req.width}x{req.height}", "-r", str(req.fps), "-i", "-",
            "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20",
            "-movflags", "+faststart", str(out_path),
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE)
        try:
            rng = random.Random(req.seed)
            for i in range(frames):
                tt = i / max(1, frames - 1)
                frame = (render_image_frame(source, req, tt) if source is not None
                         else render_frame(req, scene, tt, rng))
                proc.stdin.write(frame.tobytes())
            proc.stdin.close()
            err = proc.stderr.read().decode("utf-8", "replace")
            if proc.wait(timeout=120) != 0:
                raise GeneratorFailed(f"ffmpeg failed: {err[-500:]}")
        except GeneratorFailed:
            raise
        except Exception as exc:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:
                pass
            raise GeneratorFailed(str(exc)) from exc
        if not out_path.exists() or out_path.stat().st_size < 1024:
            raise GeneratorFailed("procedural generator produced an empty/invalid file")
        return GenerationResult(out_path, self.name, req.width, req.height,
                                req.duration_seconds, req.fps)
