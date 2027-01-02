"""Keep only an unambiguous classification. No text is spoken straight from an AI reply."""
def decode(style, data):
    def nonempty(v):
        if v is None or v is False:
            return False
        if type(v) in (str, list, dict):
            return len(v) > 0
        if type(v) in (int, float):
            return v != 0
        return True

    def eq_str(v, target):
        return type(v) is str and v == target

    def optional(d, key, target):
        return key not in d or eq_str(d[key],target)

    def pick(text):
        if type(text) is not str:
            return 'note'
        cleaned = text.strip()
        if cleaned == 'hours':
            return 'hours'
        if cleaned == 'location':
            return 'location'
        return 'note'

    def pick_block(content, btype):
        if type(content) is not list or len(content) != 1:
            return 'note'
        block = content[0]
        if type(block) is not dict or block.get('delta') is not None or not eq_str(block.get('type'), btype):
            return 'note'
        return pick(block.get('text'))

    if type(style) is not str or type(data) is not dict or nonempty(data.get('error')) or data.get('delta') is not None:
        return 'note'
    if style == 'chat':
        choices = data.get('choices')
        if eq_str(data.get('object'), 'chat.completion.chunk') or type(choices) is not list or len(choices) != 1:
            return 'note'
        choice = choices[0]
        if type(choice) is not dict or choice.get('delta') is not None or not optional(choice, 'finish_reason', 'stop'):
            return 'note'
        msg = choice.get('message')
        if type(msg) is not dict or 'delta' in msg or not optional(msg, 'role', 'assistant'):
            return 'note'
        if any(nonempty(msg.get(k)) for k in ('tool_calls', 'function_call', 'refusal')):
            return 'note'
        return pick(msg.get('content'))
    if style == 'responses':
        dtype = data.get('type')
        if type(dtype) is str and (dtype == 'error' or dtype.startswith('response.')):
            return 'note'
        if not eq_str(data.get('status'), 'completed') or type(data.get('output')) is not list:
            return 'note'
        msg = None
        for item in data['output']:
            if type(item) is not dict:
                return 'note'
            itype = item.get('type')
            if eq_str(itype, 'reasoning'):
                continue
            if eq_str(itype, 'message') and msg is None:
                msg = item
                continue
            return 'note'
        if msg is None or not eq_str(msg.get('role'), 'assistant') or not optional(msg, 'status', 'completed'):
            return 'note'
        return pick_block(msg.get('content'), 'output_text')
    if style == 'messages':
        if not optional(data, 'type', 'message'):
            return 'note'
        if not eq_str(data.get('role'), 'assistant') or not eq_str(data.get('stop_reason'), 'end_turn'):
            return 'note'
        return pick_block(data.get('content'), 'text')
    return 'note'
