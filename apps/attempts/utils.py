"""Helper utilities for participant attempts and result formatting."""


def format_duration_seconds(total_seconds: int) -> str:
    """Format a duration in seconds into a human-readable string like '12m 05s'."""
    seconds = max(0, int(total_seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    if minutes > 0:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"
