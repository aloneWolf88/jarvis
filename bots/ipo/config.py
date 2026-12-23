# -*- coding: utf-8 -*-
"""ipo 모듈 경로 설정. 실행 위치와 무관하도록 프로젝트 루트 기준 절대 경로를 쓴다."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "data" / "ipo.db"
SEED_CSV = ROOT / "data" / "seed" / "ipo_seed_20261222.csv"
