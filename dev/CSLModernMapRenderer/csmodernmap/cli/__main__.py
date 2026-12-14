import multiprocessing

from . import entry

if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(entry())
