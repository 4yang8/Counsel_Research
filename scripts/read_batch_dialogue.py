#!/usr/bin/env python3
"""Expand a compact dialogue and its shared prefix, without changing source files."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from storage.batch_store import read_document

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dialogue',type=Path)
    args=parser.parse_args()
    print(json.dumps(read_document(args.dialogue),ensure_ascii=False,indent=2))
