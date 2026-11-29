"""Panel health logic: image classification (stub) + combined diagnosis."""
from pathlib import Path

LABELS = ["clean", "dusty", "bird_droppings", "shaded", "damaged"]


def classify_image(path: Path):
    """Return (label, confidence) for a camera image.

    TODO: replace this stub with your trained model. Example with Keras:

        model = tf.keras.models.load_model("model/panel_health.keras")   # load once at import
        img = tf.keras.utils.load_img(path, target_size=(224, 224))
        x = tf.keras.utils.img_to_array(img)[None] / 255.0
        probs = model.predict(x)[0]
        return LABELS[int(probs.argmax())], float(probs.max())
    """
    return "unknown", 0.0


def diagnose(efficiency, label, daytime):
    """Combine electrical efficiency with the latest camera label."""
    label = label or "unknown"
    if label == "damaged":
        return {"status": "fault", "message": "The camera sees physical damage. Inspect the panel."}
    if not daytime:
        return {"status": "idle", "message": "Low-light hours. Health checks resume in daytime."}
    low = efficiency is not None and efficiency < 70
    dirty = label in ("dusty", "bird_droppings")
    if dirty and low:
        return {"status": "warning", "message": "Output is low and the camera sees dirt. Clean the panel."}
    if dirty:
        return {"status": "watch", "message": "Dirt is visible but output is still normal."}
    if label == "shaded":
        return {"status": "watch", "message": "Part of the panel is shaded."}
    if low and label == "clean":
        return {"status": "warning", "message": "Output is low but the panel looks clean. Check wiring, shading or an electrical fault."}
    if low:
        return {"status": "warning", "message": "Output is low. Upload a camera image to find the cause."}
    return {"status": "healthy", "message": "Panel is working normally."}
