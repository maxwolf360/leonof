import emoji


def unicode_reaction_key(value):
    # Match emoji presentation variants without changing the text used for display.
    return value.replace("\ufe0f", "")


def parse_unicode_emoji(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if emoji.is_emoji(value):
        return value
    key = unicode_reaction_key(value)
    return key if emoji.is_emoji(key) else None


def matching_emoji(value, configured):
    if not value:
        return None
    if value in configured:
        return value
    key = unicode_reaction_key(value)
    return next((entry for entry in configured if unicode_reaction_key(entry) == key), None)
