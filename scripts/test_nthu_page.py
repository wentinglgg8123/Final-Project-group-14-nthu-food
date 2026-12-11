import requests

URL = "https://ddfm.site.nthu.edu.tw/p/404-1494-256455.php?Lang=zh-tw"

response = requests.get(
    URL,
    headers={"User-Agent": "Mozilla/5.0"},
    timeout=20,
)

print("HTTP 狀態碼：", response.status_code)
print("HTML 長度：", len(response.text))

keywords = [
    "7-ELEVEN",
    "麥當勞",
    "比司多早午餐",
]

for keyword in keywords:
    print(f"{keyword}：", keyword in response.text)

print("\n========== 餐廳 HTML 結構 ==========")

for keyword in keywords:
    index = response.text.find(keyword)

    if index != -1:
        print(f"\n--- {keyword} ---")
        print(response.text[max(0, index - 800):index + 1500])