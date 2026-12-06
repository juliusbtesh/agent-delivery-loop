"""Read simple Markdown evidence without interpreting quoted or fenced examples."""
import re


HEADING = re.compile(r'^ {0,3}(?P<level>#{1,6})[^\S\r\n]+(?P<title>.+?)[ \t]*#*[ \t]*$')
LIST_PREFIX = re.compile(r'^(?:[-+*•–—]|\d+[.)])[^\S\r\n]+')
FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})')


def evidence_lines(text):
    """Yield plain Markdown lines, discarding blockquotes and code fences."""
    fence = None
    for line in text.splitlines():
        line = line.removeprefix('\ufeff')
        marker = FENCE.match(line)
        if marker:
            run = marker[1]
            if fence is None:
                fence = run
            elif run[0] == fence[0] and len(run) >= len(fence) and not line[marker.end():].strip():
                fence = None
            continue
        if fence is None and not line.lstrip().startswith('>') and not line.startswith(('\t', '    ')):
            yield line


DISPLAY_SPACES = str.maketrans({'\u00a0': ' ', '\u2007': ' ', '\u2009': ' ', '\u202f': ' ' })


def display_spaces(text):
    """Standardize spacing from rich text in labels and prose."""
    return text.translate(DISPLAY_SPACES)


DISPLAY_QUOTES = str.maketrans('“”‘’', chr(34) * 2 + chr(39) * 2)


def display_quotes(text):
    """Read typographic quotation marks as display wrappers."""
    return text.translate(DISPLAY_QUOTES)


def undecorate(value):
    return value.strip().strip('*_`').strip()


def unwrapped_value(value):
    """Remove paired Markdown around a field value without trimming literal punctuation."""
    value = value.strip()
    while (match := re.fullmatch(r'(?P<marker>`+|\*{1,3}|_{1,3})(.+)(?P=marker)', value)):
        # A SHA and a separate formatted branch on the same line are two spans.
        if match['marker'] in match[2]:
            break
        value = match[2].strip()
    return value


def metadata_values(text, *names):
    """Read labeled values, including a heading followed by its first content line."""
    names = {name.casefold() for name in names}
    values = []
    pending = False
    for line in evidence_lines(text):
        if not line.strip():
            continue
        heading = HEADING.match(line)
        item = LIST_PREFIX.sub('', heading['title'] if heading else line.strip())
        if pending:
            # A new heading ends the previous field even when it had no value.
            values.append('' if heading else unwrapped_value(item))
            pending = False
        if item.startswith('|') and item.endswith('|'):
            cells = item.strip('|').split('|')
            if len(cells) == 2 and display_spaces(undecorate(cells[0])).casefold() in names:
                values.append(unwrapped_value(cells[1]))
            continue
        label, *values_after_label = re.split(r'[:：]', item, maxsplit=1)
        separator = bool(values_after_label)
        value = values_after_label[0] if separator else ''
        if display_spaces(undecorate(label)).casefold() in names:
            marker = re.match(r'^(`+|\*{1,3}|_{1,3})', label.strip())
            if marker and not label.strip().endswith(marker[1]):
                # In **Label:** the closing emphasis is on the value side.
                value = value.removeprefix(marker[1])
            if separator and value.strip():
                values.append(unwrapped_value(value))
            elif heading or separator or item.startswith(('**', '__')):
                pending = True
    if pending:
        values.append('')
    return values
