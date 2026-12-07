# --- Version ------------------------------------------------------------
__version__ = "limits.py 5.1.674"

# --- Version history ----------------------------------------------------
# v5.1.674: the comments name the owner's rule (OR-2, OR-3, OR-6), no longer a private document
# v0.0.5: Initial parser limits

# Caps for anything whose size or count comes from the message itself (OR-3).
MAXIMUM_MIME_DEPTH: int = 20
MAXIMUM_PARTS: int = 1000
MAXIMUM_HEADER_SECTION_BYTES: int = 1024 * 1024
MAXIMUM_PART_BYTES: int = 256 * 1024 * 1024
MAXIMUM_DEFECTS: int = 50
