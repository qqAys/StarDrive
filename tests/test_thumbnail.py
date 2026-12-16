from base64 import b64decode
from io import BytesIO
from unittest.mock import Mock

from PIL import Image
import pytest

from app.services.thumbnail import MAX_BYTES, thumbnail


@pytest.mark.parametrize("size", [0, MAX_BYTES + 1])
def test_skip_before_read(size):
    manager = Mock()
    assert (
        thumbnail(manager, dict(icon="image", metadata_size=size, path="x.png")) is None
    )
    manager.download_file_with_stream.assert_not_called()


def test_thumbnail_is_bounded_and_drops_metadata():
    source = BytesIO()
    Image.new("RGB", (640, 480)).save(source, format="JPEG", comment=b"not public")
    data = source.getvalue()
    manager = Mock()
    manager.download_file_with_stream.return_value = (
        chunk for chunk in [data[:5], data[5:]]
    )
    url = thumbnail(manager, dict(icon="image", metadata_size=len(data), path="a.jpg"))
    manager.download_file_with_stream.assert_called_once_with("a.jpg", 0, len(data))
    decoded = b64decode(url.split(",")[1])
    assert b"not public" not in decoded
    with Image.open(BytesIO(decoded)) as tile:
        assert tile.width <= 320 and tile.height <= 200


def test_short_read_releases_stream():
    closed = []

    def content():
        try:
            yield b"x"
        finally:
            closed.append(True)

    manager = Mock()
    manager.download_file_with_stream.return_value = content()
    assert thumbnail(manager, dict(icon="image", metadata_size=8, path="a.jpg")) is None
    assert closed
