
import pandas as pd

ocr_data = pd.read_csv(r"D:\Med\Medicine data set\ocr_results.csv")
medicine_data = pd.read_csv(r"D:\Med\Medicine data set\table.csv")

print("OCR Dataset Shape:", ocr_data.shape)
print("Medicine Dataset Shape:", medicine_data.shape)

print("\nOCR Dataset:")
print(ocr_data.head())

print("\nMedicine Dataset:")
print(medicine_data.head())

print("\nMedicine Dataset Columns:")
print(medicine_data.columns.tolist())
