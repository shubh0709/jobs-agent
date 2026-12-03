from agent.redact import redact

# Invisible characters, named so the source file contains no hidden characters itself.
ZWSP = chr(0x200B)  # zero-width space
ZWNJ = chr(0x200C)  # zero-width non-joiner
ZWJ = chr(0x200D)  # zero-width joiner
LRM = chr(0x200E)  # left-to-right mark
BOM = chr(0xFEFF)  # byte order mark / zero-width no-break space
SHY = chr(0x00AD)  # soft hyphen
WJ = chr(0x2060)  # word joiner
RLO = chr(0x202E)  # right-to-left override


def test_long_digit_runs_are_masked():
    assert redact("Account 123456789012 debited") == "Account [NUMBER] debited"
    assert redact("Your code 482913") == "Your code [NUMBER]"




















# ---- invisible characters (marketing "preheader" padding) ----












RUPEE = chr(0x20B9)
EURO = chr(0x20AC)










