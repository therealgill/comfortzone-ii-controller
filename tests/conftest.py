import os

# Zone writes normally re-read the panel in the background. Tests want the result straight away.
os.environ.setdefault("CZ2_VERIFY_ASYNC", "0")
