"""Publish a complete JPEG to the uploader without exposing an in-progress write."""
import os
import tempfile


def save_image(path, frame, imwrite):
    # Keep the .jpg suffix for OpenCV and avoid the sidecar's sn_*.jpg glob.
    with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), prefix=".capture-",
                                     suffix=".jpg", delete=False) as tmp:
        name = tmp.name
    try:
        if not imwrite(name, frame) or not os.path.getsize(name):
            raise OSError("JPEG 写入失败")
        os.replace(name, path)
    finally:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass
