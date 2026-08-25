-- Cria o database usado pela Evolution API (só roda na 1ª inicialização do volume).
-- Em volumes já existentes: docker compose exec db createdb -U transparency evolution
SELECT 'CREATE DATABASE evolution'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'evolution')\gexec
