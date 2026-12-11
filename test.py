
from main import find_medicine_matches


def test_amoxicillin():
    ocr_text = "Amoxicillin 500 mg Capsules"

    results, evidence = find_medicine_matches(ocr_text)

    assert results, "No medicine matches returned"

    names = [
        str(result.get("name", "")).lower()
        for result in results
    ]

    assert any("amoxicillin" in name for name in names), (
        "Expected amoxicillin match was not found"
    )

    print("PASS: Amoxicillin search test")


def test_ibuprofen():
    ocr_text = "Ibuprofen 200 mg Tablets"

    results, evidence = find_medicine_matches(ocr_text)

    assert results, "No medicine matches returned"

    names = [
        str(result.get("name", "")).lower()
        for result in results
    ]

    assert any("ibuprofen" in name for name in names), (
        "Expected ibuprofen match was not found"
    )

    print("PASS: Ibuprofen search test")


if __name__ == "__main__":
    test_amoxicillin()
    test_ibuprofen()

    print("All basic medicine tests completed.")
