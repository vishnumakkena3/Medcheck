
from main import find_medicine_matches
import time


test_cases = [
    {
        "medicine": "Paracetamol",
        "ocr": "Paracetamol 500 mg Tablets"
    },
    {
        "medicine": "Ibuprofen",
        "ocr": "Ibuprofen 200 mg Tablets"
    },
    {
        "medicine": "Amoxicillin",
        "ocr": "Amoxicillin 500 mg Capsules"
    },
    {
        "medicine": "Cetirizine",
        "ocr": "Cetirizine 10 mg Tablets"
    },
    {
        "medicine": "Azithromycin",
        "ocr": "Azithromycin 250 mg Tablets"
    },
    {
        "medicine": "Promethazine",
        "ocr": "Promethazine 25 mg Tablets"
    }
]


def run_tests():
    total = 0
    passed = 0

    for case in test_cases:
        total += 1

        medicine = case["medicine"]
        ocr_text = case["ocr"]

        start_time = time.perf_counter()

        try:
            results, evidence = find_medicine_matches(ocr_text)

            elapsed = time.perf_counter() - start_time

            names = [
                str(result.get("name", "")).lower()
                for result in results
            ]

            correct = any(
                medicine.lower() in name
                for name in names
            )

            if correct:
                passed += 1
                status = "PASS"
            else:
                status = "FAIL"

            print(f"\nMedicine: {medicine}")
            print(f"Status: {status}")
            print(f"Processing time: {elapsed:.4f} seconds")
            print(f"Matches returned: {len(results)}")

        except Exception as error:
            print(f"\nMedicine: {medicine}")
            print(f"Status: ERROR")
            print(f"Details: {error}")

    print("\n========== TEST SUMMARY ==========")
    print(f"Total tests: {total}")
    print(f"Passed: {passed}")
    print(f"Failed: {total - passed}")


if __name__ == "__main__":
    run_tests()

