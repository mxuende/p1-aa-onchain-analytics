"""
手写的以太坊 ABI 解码基础函数（不依赖 web3 等第三方库）。

解决什么问题：链上日志（log）里的数字和地址都是一长串十六进制字符，必须按 ABI 规则"切开、翻译"
才能变成可以分析的字段（谁、花了多少 gas、成功没有……）。

ABI 编码的核心规则（常见要点）：
1. 每个字段占一个"字"（word）：32 字节 = 64 个十六进制字符（1 字节 = 2 个十六进制字符）；
2. 数字是大端序（高位在前），左边补 0；
3. 有符号整数（int256、int24……）用"二进制补码"：最高位是 1 就是负数，真实值 = 无符号值 − 2^256；
4. address 只有 20 字节，放在一个字的最右边（左边 12 字节补 0）；
5. bool 就是 0 或 1；
6. bytes / string 是"动态类型"：原位置只放一个偏移量（从 data 开头数第几个字节），
   偏移量指向的地方先放长度，再放内容。
7. 事件里标了 indexed 的参数不在 data 里，而是放在 topics 里（topics[0] 是事件签名）。
"""

WORD_HEX = 64            # 一个字 = 32 字节 = 64 个十六进制字符
TWO_256 = 1 << 256       # 2 的 256 次方，补码换算用


def strip_0x(hex_str: str) -> str:
    """去掉 0x 前缀并统一成小写（链上数据有时大写、有时小写，统一后才能比较）。"""
    s = (hex_str or "").lower()
    return s[2:] if s.startswith("0x") else s


def split_words(data_hex: str) -> list[str]:
    """把 data 切成一个个 64 字符的字。例如 4 个字段的 data 有 2 + 4×64 = 258 个字符。"""
    body = strip_0x(data_hex)
    return [body[i:i + WORD_HEX] for i in range(0, len(body), WORD_HEX)]


def word_to_uint(word: str) -> int:
    """无符号整数：直接按 16 进制转成 Python 整数（Python 整数没有上限，256 位也不会溢出）。"""
    return int(word, 16)


def word_to_int(word: str) -> int:
    """有符号整数（补码）：最高位为 1（第一个十六进制字符 ≥ 8）表示负数，要减去 2^256。

    例：-1 编码成 64 个 f；无符号读是 2^256 − 1，减去 2^256 正好得到 -1。
    int24 等较短的有符号类型在 ABI 里也会"符号扩展"成 256 位，所以同一个函数通用。
    """
    value = int(word, 16)
    return value - TWO_256 if value >= TWO_256 // 2 else value


def word_to_bool(word: str) -> bool:
    return int(word, 16) != 0


def word_to_address(word: str) -> str:
    """地址 = 一个字的最后 40 个十六进制字符（20 字节）。topics 里的地址也用这个函数。"""
    return "0x" + strip_0x(word)[-40:]


def read_dynamic_bytes(data_hex: str, head_index: int) -> str:
    """读取动态 bytes 字段，返回 0x 开头的十六进制字符串。

    head_index：这个 bytes 参数在"头部"排第几个字（从 0 开始数）。
    步骤：① 头部那个字是偏移量（单位：字节）；② 偏移处的字是长度（字节数）；③ 紧接着是内容。
    """
    body = strip_0x(data_hex)
    words = split_words(body)
    offset_bytes = word_to_uint(words[head_index])
    start = offset_bytes * 2                       # 字节 → 十六进制字符：×2
    length_bytes = word_to_uint(body[start:start + WORD_HEX])
    content_start = start + WORD_HEX
    return "0x" + body[content_start:content_start + length_bytes * 2]
