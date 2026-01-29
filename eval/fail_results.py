import json

INPUT_FILE = "eval_results.json"
OUTPUT_FILE = "failed_results.json"

def extract_failed_cases(input_path, output_path):
    with open(input_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    failed = [item for item in data if item.get("status") == "fail"]

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(failed, f, indent=2)

    print(f"Saved {len(failed)} failed cases to {output_path}")

if __name__ == "__main__":
    extract_failed_cases(INPUT_FILE, OUTPUT_FILE)
