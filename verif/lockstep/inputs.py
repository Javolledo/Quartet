"""Generate the dictionary and bench programs from the public assembler."""
from pathlib import Path
import sys
sys.path.insert(0, '../../sw')
from quartet.asm import assemble_file
from quartet.disasm import disassemble_word

with open('build/asm.txt','w') as stream:
    for word in range(65536):
        print(disassemble_word(word), file=stream)
with open('build/examples.txt','w') as stream:
    for path in ('uart/tx', 'uart/rx', 'i2c/controller', 'spi/send'):
        a = assemble_file(Path('../bench/examples',path+'.s'))
        print(len(a.words), *a.words, len(a.data), file=stream)
        for k, v in a.data.items():
            print(k, v, file=stream)
