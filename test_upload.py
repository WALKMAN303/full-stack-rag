import requests
import time

# Create a dummy file
with open("test.txt", "w") as f:
    f.write("This is a test file.")

try:
    with open("test.txt", "rb") as f:
        files = {"file": ("test.txt", f)}
        response = requests.post("http://127.0.0.1:8000/api/sources", files=files)
        print(response.status_code)
        print(response.text)
except Exception as e:
    print(f"Error: {e}")
