import json

def main():
    file_path = "data/seeds/wisdom_seed_batch_01.json"
    with open(file_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    # Modifications requested by the user
    # 1. 辛弃疾
    # 2. 柳永
    # 3. 孟浩然
    
    # Rollbacks requested by the user for hallucinated details
    rollback_map = {
        "上海古籍出版社1989年版《刘禹锡集笺证》": "上海古籍出版社版",
        "中华书局2014年点校本《杜诗详注》": "中华书局版",
        "中华书局2012年点校本《庄子集释》": "中华书局版",
        "中华书局1997年点校本《王维集校注》": "中华书局版",
        "中华书局1979年点校本《柳河东集》": "中华书局版",
        "人民文学出版社2008年版《剑南诗稿校注》": "人民文学出版社版",
        "中华书局1979年点校本《陶渊明集》": "中华书局版",
        "中华书局1989年点校本《王子安集注》": "中华书局版",
        "上海古籍出版社1992年版《王阳明全集》": "上海古籍出版社版",
        "上海古籍出版社1999年版《纳兰词笺注》": "上海古籍出版社版",
        "中华书局1988年点校本《李商隐诗歌集解》": "中华书局版",
        "中华书局1990年版《张曲江集》": "中华书局版",
        "中华书局版《全元曲》": "人民文学出版社版", # In my script: "马致远": "中华书局版《全元曲》", originally it was probably 人民文学出版社版 (from generate_seeds.py line 398)
        "中华书局1979年点校本《白居易集》": "中华书局版",
        "上海古籍出版社1986年版《全唐诗》": "中华书局版", # Originally for 张继 I put 中华书局版 in generate_seeds.py line 391
        "中华书局1977年点校本《李太白全集》": "中华书局版", # Just in case
        "中华书局1980年点校本《论语译注》": "中华书局版"    # Just in case
    }

    # Fix specific errors from generate_seeds.py for generic fallback mapping
    # Let's check author name for fallback if needed.
    
    for item in data:
        c = item["content"]
        edition = c.get("edition")
        author = c.get("author_name")
        
        # Exact fixes
        if author == "辛弃疾":
            if "稼轩词编年笺注" in edition:
                c["edition"] = "上海古籍出版社2007年版《稼轩词编年笺注》"
        elif author == "柳永":
            if "乐章集校注" in edition:
                c["edition"] = "中华书局2012年点校本《乐章集校注》"
        elif author == "孟浩然":
            if "孟浩然诗集笺注" in edition:
                c["edition"] = "上海古籍出版社2000年版《孟浩然诗集笺注》"
        else:
            # Rollback hallucinated ones
            if edition in rollback_map:
                c["edition"] = rollback_map[edition]
            elif author == "张继" and edition == "上海古籍出版社1986年版《全唐诗》":
                c["edition"] = "中华书局版"
            elif author == "马致远" and edition == "中华书局版《全元曲》":
                c["edition"] = "人民文学出版社版"
                
    with open(file_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

if __name__ == "__main__":
    main()
