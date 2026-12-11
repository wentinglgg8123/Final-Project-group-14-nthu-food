
import ast
import requests

URL = "https://ddfm.site.nthu.edu.tw/p/404-1494-256455.php?Lang=zh-tw"

response = requests.get(
    URL,
    headers={"User-Agent": "Mozilla/5.0"},
    timeout=20,
)
response.raise_for_status()

html = response.text

# 找到 restaurantsData 的起始位置
start = html.find("const restaurantsData = [")

if start == -1:
    raise ValueError("找不到 restaurantsData")

# 找到陣列的左中括號
start = html.find("[", start)

# 使用括號配對，找出陣列結尾
depth = 0
in_string = False
quote = None
escape = False
end = -1

for i in range(start, len(html)):
    char = html[i]

    if in_string:
        if escape:
            escape = False
        elif char == "\\":
            escape = True
        elif char == quote:
            in_string = False
        continue

    if char in ("'", '"', "`"):
        in_string = True
        quote = char
    elif char == "[":
        depth += 1
    elif char == "]":
        depth -= 1

        if depth == 0:
            end = i + 1
            break

if end == -1:
    raise ValueError("找不到 restaurantsData 的結尾")

data_text = html[start:end]

# 將 JavaScript 陣列解析成 Python 資料
restaurants_data = ast.literal_eval(data_text)

restaurants = []

for building in restaurants_data:
    building_name = building.get("building", "")

    for restaurant in building.get("restaurants", []):
        restaurants.append({
            "building": building_name,
            **restaurant,
        })

print("餐廳總數：", len(restaurants))
print()

for restaurant in restaurants:
    print("店名：", restaurant.get("name"))
    print("地點：", restaurant.get("area"))
    print("電話：", restaurant.get("phone"))
    print("營業時間：", restaurant.get("schedule"))
    print("備註：", restaurant.get("note"))
    print("-" * 40)
