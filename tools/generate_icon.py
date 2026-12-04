import os
from PIL import Image, ImageDraw


def create_barem_icon(output_path: str) -> None:
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Koyu karbon yuvarlatilmis kare zemin
    draw.rounded_rectangle([(12, 12), (244, 244)], radius=46, fill=(21, 22, 24, 255), outline=(48, 51, 58, 255), width=4)

    # Uc kademeli Barem sutunu (Bakir, Fildisi, Yumusak Bakir)
    # 1. Sutun
    draw.rounded_rectangle([(48, 134), (92, 204)], radius=8, fill=(212, 75, 30, 255))
    # 2. Sutun
    draw.rounded_rectangle([(106, 92), (150, 204)], radius=8, fill=(244, 243, 238, 255))
    # 3. Sutun
    draw.rounded_rectangle([(164, 52), (208, 204)], radius=8, fill=(212, 75, 30, 175))

    img.save(
        output_path,
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )


if __name__ == "__main__":
    target = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "assets", "barem.ico"))
    create_barem_icon(target)
    print(f"Ikon olusturuldu: {target}")
