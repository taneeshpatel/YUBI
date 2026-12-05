.PHONY: run test web train compare benchmarks backup lint typecheck

run:
	python -m aegis.replay --market synthetic --output runs/sample

replay-real:
	python -m aegis.replay --market real --output runs/real_2y

test:
	python -m unittest discover -v

web:
	python -m uvicorn aegis.web:create_app --factory --host 127.0.0.1 --port 8765

train:
	python -m aegis.train

compare:
	python -m aegis.compare

benchmarks:
	python -m benchmarks.run_benchmarks

backup:
	python -m scripts.backup_restore_drill

typecheck:
	npm --prefix frontend run build

lint:
	python -m compileall -q aegis tests benchmarks scripts
