"""Validate local image pixels without changing Pillow's process-wide policy."""
from PIL import Image, ImageFile


class LocalImageDecodeError(ValueError):
    """The existing local file could not be fully decoded."""


def inspect_local_image(path):
    if ImageFile.LOAD_TRUNCATED_IMAGES:
        raise RuntimeError('STRICT_IMAGE_DECODER_REQUIRED: truncated-image mode is enabled')
    try:
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            info = {'width': image.width, 'height': image.height, 'format': image.format}
            frames = getattr(image, 'n_frames', 1)
            for frame in range(frames):
                image.seek(frame)
                image.load()
    except Exception as error:
        raise LocalImageDecodeError(type(error).__name__ + ': ' + str(error)[:240]) from error
    return dict(info, decoded_frames=frames, pixel_decode_validation='pillow_strict_all_frames_v1')
