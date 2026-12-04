# Fixed total-return multipliers for sums 0 through 27.
HALF = (999, 328, 180, 105, 75, 45, 38, 27, 22, 19, 17, 16, 14, 13)
SUM_ODDS = HALF + HALF[::-1]

def winning_tags(digits):
    a, b, c = sorted(digits)
    total = a + b + c
    size = '小' if total <= 13 else '大'
    parity = '单' if total % 2 else '双'
    tags = {size, parity, size + parity, '数字' + str(total)}
    if total <= 5:
        tags.add('极小')
    if total >= 22:
        tags.add('极大')
    if a == c:
        tags.add('豹子')
    elif a == b or b == c:
        tags.add('对子')
    elif b == a + 1 and c == b + 1:
        tags.add('顺子')
    return tags

RATES = {'大':20,'小':20,'单':20,'双':20,'大单':42,'小双':42,'大双':46,'小单':46,
         '极大':150,'极小':150,'豹子':880,'顺子':180,'对子':34}

def rate(tag):
    return SUM_ODDS[int(tag[2:])] * 10 if tag.startswith('数字') else RATES[tag]

def points(tenths):
    whole, fraction = divmod(abs(tenths), 10)
    return ('-' if tenths < 0 else '') + str(whole) + ('.'+str(fraction) if fraction else '')
