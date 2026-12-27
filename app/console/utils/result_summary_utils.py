"""Length limit for run summaries, with a visible sign when a text was cut."""


def cut_with_mark(*, text: str, total_chars: int, max_chars: int) -> str:
    """Keep a text within a length limit, ending a cut one with a line that names its full length.

    Args:
        text: Whole text, or at least its first ``max_chars`` characters.
        total_chars: Length of the whole text.
        max_chars: Most characters the result may hold, the mark included.
    Return:
        The text as it is when it fits, otherwise its beginning and the mark.
    """
    if total_chars <= max_chars:
        return text
    mark = "\n[길이 한도로 잘림: 전체 {total}자 중 앞 {kept}자만 남김]"
    kept = max_chars - len(mark.format(total=total_chars, kept=total_chars))
    return text[:kept] + mark.format(total=total_chars, kept=kept)
