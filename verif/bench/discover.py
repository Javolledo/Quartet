"""Load exactly one test folder in this simulator process."""
import os
import sys
sys.path[:0] = os.environ["QUARTET_PATH"].split(os.pathsep)
from protocol import *
