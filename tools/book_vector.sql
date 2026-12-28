\encoding UTF8
-- book 벡터 검색 테이블 (jarvis DB, jarvis 계정으로 실행)
CREATE TABLE IF NOT EXISTS book_chunk (
  id        bigserial PRIMARY KEY,
  book      text NOT NULL,
  file      text NOT NULL,
  chunk_no  int  NOT NULL,
  content   text NOT NULL,
  hash      text NOT NULL,          -- 바뀐 절만 다시 색인
  embedding vector(1024) NOT NULL,  -- bge-m3 차원
  UNIQUE (book, file, chunk_no)
);
