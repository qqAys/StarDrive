"""Bounded, metadata-free thumbnails. No public URLs or persistent cache."""

from base64 import b64encode
from contextlib import closing
from io import BytesIO

from PIL import Image, ImageOps

MAX_BYTES = 2 * 1024 * 1024


def thumbnail(manager, row):
    size = row["metadata_size"]
    if row["icon"] != "image" or not 0 < size <= MAX_BYTES:
        return None
    source = BytesIO()
    with closing(manager.download_file_with_stream(row["path"], 0, size)) as stream:
        for block in stream:
            if source.tell() + len(block) > size:
                return None
            source.write(block)
    if source.tell() != size:
        return None
    with Image.open(source, formats=("JPEG", "PNG", "WEBP")) as image:
        if image.width * image.height > 12_000_000 or getattr(
            image, "is_animated", False
        ):
            return None
        image.thumbnail((320, 200))
        oriented = ImageOps.exif_transpose(image).convert("RGBA")
        tile = Image.new("RGB", oriented.size, "white")
        tile.paste(oriented, mask=oriented.getchannel("A"))
        tile.info.clear()
        result = BytesIO()
        tile.save(result, format="JPEG", quality=78)
        return "data:image/jpeg;base64," + b64encode(result.getvalue()).decode("ascii")
