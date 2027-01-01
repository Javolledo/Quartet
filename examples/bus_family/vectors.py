"""What protocol.py sends and sigrok_cases.py expects. No imports of the bench."""
NES = [set(), {"A"}, {"Start"}, {"A", "Right"}, {"B", "Select", "Up", "Down", "Left"}]
SSI = [0, 1, 0x155555, 0x0ABCDEF, (1 << 25) - 1, 0x1000000]
SSI_13 = [0, 0x1FFF, 0x0AAA, 1234]
ADC = [0xABC, 0x555, 0xAAA, 0x001, 0x7FF]

MAX7219 = [(15, 0), (9, 0xFF), (10, 8), (11, 7), (12, 1), (1, 0), (2, 1), (3, 9), (8, 0x8F)]

BLOCK0 = bytes((i * 7 + 3) & 0xFF for i in range(512))
BLOCK1 = bytes((i * 31 + 0x5A ^ i >> 8) & 0xFF for i in range(512))

IODIR_VALUE, INPUTS = 0x0F, 0x05            # GP0 to GP3 are inputs, and their level

SMBUS_ADDRESS = 0x0B
SMBUS_WORDS = [(0x09, 0x2EE0), (0x0A, 0xFF38), (0x08, 0x0BB8)]
