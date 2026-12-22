"""Only expose the metrics needed by checkpoint compilation and assertions."""
from Schema.validators import VALIDATORS

METRICS = {key: spec.metrics for key, spec in VALIDATORS.items()}
