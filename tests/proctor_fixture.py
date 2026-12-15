import base64
import io
from PIL import Image, ImageDraw


def photo(reverse=False, size=(640, 480)):
    image = Image.new("RGB", size, "white")
    x = size[0] // 2
    ImageDraw.Draw(image).rectangle((x if reverse else 0, 0, size[0] if reverse else x, size[1]), fill="gray")
    buf = io.BytesIO()
    image.save(buf, "JPEG")
    return base64.b64encode(buf.getvalue()).decode()


def checks():
    return dict(mic_ok=True, mic_live=True, screen_shared=True, vision_ok=True, single_display=True,
                extensions_checked=True, room_checked=True, room=photo(), desk=photo(True),
                selfie=photo(), id_photo=photo(True), face_distance=0.4, liveness=True, id_name_match=True)
