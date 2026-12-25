from __future__ import annotations

import io
import secrets
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw, ImageFilter, ImageOps

MilkAvatarCharacter = Literal["nailong", "naiwa"]
ASSET_DIR = Path(__file__).with_name("assets")
CHARACTER_ASSETS = {
    character: tuple(
        ASSET_DIR / (
            f"{character}-avatar.png"
            if index == 1
            else f"{character}-avatar-{index}.png"
        )
        for index in range(1, 9)
    )
    for character in ("nailong", "naiwa")
}
CHARACTER_COLORS = {
    "nailong": "#f4c542",
    "naiwa": "#91a95f",
}


def render_milk_avatar(
    avatar_bytes: bytes,
    character: MilkAvatarCharacter,
    *,
    size: int = 512,
) -> bytes:
    """把群友头像套入奶龙或奶蛙头像框，不调用生成模型。"""
    if character not in CHARACTER_ASSETS:
        raise ValueError("不支持的奶化角色")

    with Image.open(io.BytesIO(avatar_bytes)) as source:
        avatar = ImageOps.fit(source.convert("RGB"), (size, size), Image.Resampling.LANCZOS)

    canvas = Image.new("RGBA", (size, size), "white")
    portrait_size = int(size * 0.72)
    portrait = ImageOps.fit(
        avatar,
        (portrait_size, portrait_size),
        Image.Resampling.LANCZOS,
    ).convert("RGBA")
    portrait_mask = Image.new("L", portrait.size, 0)
    ImageDraw.Draw(portrait_mask).ellipse(
        (0, 0, portrait_size - 1, portrait_size - 1),
        fill=255,
    )
    portrait.putalpha(portrait_mask)

    offset = ((size - portrait_size) // 2, int(size * 0.09))
    frame = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    frame_draw = ImageDraw.Draw(frame)
    frame_box = (
        offset[0] - 13,
        offset[1] - 13,
        offset[0] + portrait_size + 13,
        offset[1] + portrait_size + 13,
    )
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).ellipse(frame_box, fill=(0, 0, 0, 70))
    shadow = shadow.filter(ImageFilter.GaussianBlur(12))
    canvas.alpha_composite(shadow, (0, 8))
    frame_draw.ellipse(frame_box, fill=CHARACTER_COLORS[character])
    frame_draw.ellipse(
        (
            offset[0] - 6,
            offset[1] - 6,
            offset[0] + portrait_size + 6,
            offset[1] + portrait_size + 6,
        ),
        fill="white",
    )
    canvas.alpha_composite(frame)
    canvas.alpha_composite(portrait, offset)

    with Image.open(secrets.choice(CHARACTER_ASSETS[character])) as source:
        mascot = source.convert("RGBA")
    mascot.thumbnail((int(size * 0.25), int(size * 0.25)), Image.Resampling.LANCZOS)
    mascot_offset = (
        size - mascot.width - int(size * 0.15),
        size - mascot.height - int(size * 0.15),
    )
    mascot_shadow = Image.new("RGBA", mascot.size, (0, 0, 0, 0))
    mascot_shadow.putalpha(
        mascot.getchannel("A").filter(ImageFilter.GaussianBlur(8)).point(
            lambda alpha: alpha // 2
        )
    )
    canvas.alpha_composite(
        mascot_shadow,
        (mascot_offset[0] + 5, mascot_offset[1] + 7),
    )
    sticker = Image.new("RGBA", mascot.size, (255, 255, 255, 0))
    sticker.putalpha(mascot.getchannel("A").filter(ImageFilter.MaxFilter(9)))
    canvas.alpha_composite(sticker, mascot_offset)
    canvas.alpha_composite(mascot, mascot_offset)

    output = io.BytesIO()
    canvas.convert("RGB").save(output, format="PNG", optimize=True)
    return output.getvalue()
