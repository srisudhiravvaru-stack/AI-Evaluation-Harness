# Trace output

Run `python .\module-4\run_module4.py --requests 30 --phase faulted --model-key model_a` from the repository root to write a 30-request JSONL trace and summary here. Run it again with `--phase fixed` to create the fixed replay. Files are generated locally because they contain run-specific model outputs and timing. Review and sanitize them before committing; never add raw personal data, API keys, or secrets.
