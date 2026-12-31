"""Generate stimuli with the software compiler. The section 10 oracle stays in C++."""
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, '../../sw')
from quartet import fabric

build = Path('build')
build.mkdir(exist_ok=True)
# compile_file puts temporary directories under the package's HERE.
# Only move its workspace. The frontend still reads counter.v beside its source.
fabric.HERE = build.resolve()
with (build / 'functions.tmp').open('w') as stream:
    for source in sorted(Path('../../sw/fabric').glob('*.v')):
        words = fabric.compile_file(source).words
        if len(words) != 39:
            raise ValueError(f'{source}: expected 39 words')
        print(source.stem, *(f'{w:04x}' for w in words), file=stream)
(build / 'functions.tmp').replace(build / 'functions.txt')
