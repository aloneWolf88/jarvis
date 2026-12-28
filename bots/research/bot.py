import os
import subprocess  
import sys  # 추가: 현재 실행 중인 venv 파이썬 경로 사용
from bots.research.modules import vector  # 추가: 리포트 벡터 검색

class ResearchBot:

    def _run(self, *args):
        BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        
        cmd = [
            # 삭제: "python",  (시스템 python이 잡혀 venv 패키지를 못 찾음)
            sys.executable,  # 수정: venv 파이썬으로 실행
            os.path.join(BASE_DIR, "bots", "research", "main.py"),  # 수정: research_bot → bots/research
            *args
        ]

        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8"
        )

        if result.returncode != 0:
            return result.stderr

        return result.stdout

    def summaries(self, name=None):               # 추가: name 받기
        print("[BOT] Detected research command::::", name)
        if name:
            return self._run("--summaries", name)  # 추가: 키워드 전달
        return self._run("--summaries")

    def stats(self):
        return self._run("--stats")

    def today(self):
        return self._run("--today")

    def yesterday(self):
        return self._run("--yesterday")

    def list_tickers(self):
        return self._run("--list-tickers")

    def list_reports(self):
        return self._run("--list-reports")

    def new(self):
        return self._run("--new")

    def ticker(self, ticker):
        return self._run("--ticker", ticker)

    def query(self, query):
        # 추가: 조건·종목이 없는 질문은 요약 의미 검색 (모델 재적재를 피해 봇 프로세스에서 실행)
        found = vector.answer(query)
        if found:
            return found
        return self._run("--query", query)

    def batch(self):
        return self._run("--batch")    

    def lookup(self, query):
        # 추가: 종목명이 아니면 요약 의미 검색
        found = vector.answer(query)
        if found:
            return found
        return self._run("--lookup", query)    
