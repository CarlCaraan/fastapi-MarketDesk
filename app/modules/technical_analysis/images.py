from base64 import b64decode
from binascii import Error as Base64Error
from io import BytesIO
from struct import error as StructError

from PIL import Image


MAX_IMAGE_BYTES = 1024**2
MAX_IMAGE_PIXELS = 16 * 1024**2
FORMATS = {
    'data:image/png;base64': 'PNG',
    'data:image/jpeg;base64': 'JPEG',
    'data:image/webp;base64': 'WEBP',
}
MAX_BASE64_CHARS = ((MAX_IMAGE_BYTES + 2) // 3) * 4
MAX_IMAGE_CHARS = max(map(len, FORMATS)) + 1 + MAX_BASE64_CHARS


def validate_image(data_url: str) -> None:
    header, _, payload = data_url.partition(',')
    image_format = FORMATS.get(header)
    if image_format is None or not payload:
        raise ValueError('Image must be a base64 PNG, JPEG, or WebP data URL')
    if len(payload) > MAX_BASE64_CHARS:
        raise ValueError('Image must be at most 1 MiB')
    try:
        data = b64decode(payload, validate=True)
    except (Base64Error, ValueError):
        raise ValueError('Image contains invalid base64') from None
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError('Image must be at most 1 MiB')

    # Parse only the declared raster format. Check dimensions before pixel decoding.
    try:
        with Image.open(BytesIO(data), formats=(image_format,)) as image:
            if not 0 < image.width * image.height <= MAX_IMAGE_PIXELS:
                raise ValueError('Image dimensions out of bounds')
            image.verify()
        # verify() does not decode pixels and invalidates the image handle.
        with Image.open(BytesIO(data), formats=(image_format,)) as image:
            image.load()
    except (OSError, SyntaxError, EOFError, IndexError, OverflowError, ValueError,
            StructError, Image.DecompressionBombError):
        raise ValueError('Image must match its declared type and contain at most 16,777,216 pixels') from None
