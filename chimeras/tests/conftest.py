import os

os.environ["NUMBA_NUM_THREADS"] = "1"      # flag_runs.py asks for this, and it cannot change after the first test
