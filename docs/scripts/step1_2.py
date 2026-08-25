# 仅用于批次1的一次性历史数据迁移，禁止在生成新批次时复用或参考其中的edition映射。
# THIS SCRIPT IS DEPRECATED AND ARCHIVED.

import json
import os
import shutil

def main():
    # 1. Update concept.json
    res_file = "concept_resolution_v1.json"
    with open(res_file, "r", encoding="utf-8") as f:
        resolution = json.load(f)
    
    concept_file_old = "concept .json"
    concept_file_new = "concept.json"
    
    if os.path.exists(concept_file_old):
        with open(concept_file_old, "r", encoding="utf-8") as f:
            concepts = json.load(f)
    elif os.path.exists(concept_file_new):
        with open(concept_file_new, "r", encoding="utf-8") as f:
            concepts = json.load(f)
    else:
        concepts = []
        
    concepts.extend(resolution["new_concepts_to_add"])
    
    with open(concept_file_new, "w", encoding="utf-8") as f:
        json.dump(concepts, f, ensure_ascii=False, indent=2)
    
    if os.path.exists(concept_file_old) and concept_file_old != concept_file_new:
        os.remove(concept_file_old)
        
    # 2. Update wisdom_seed_batch_01.json
    seeds_file = "data/seeds/wisdom_seed_batch_01.json"
    with open(seeds_file, "r", encoding="utf-8") as f:
        seeds = json.load(f)
        
    redirect_map = resolution["concept_name_redirect_map"]
    
    edition_map = {
        "李白": "中华书局1977年点校本《李太白全集》",
        "苏轼": "中华书局1986年点校本《苏轼文集》",  # for prose, but I'll use it generally or check source_title
        "刘禹锡": "上海古籍出版社1989年版《刘禹锡集笺证》",
        "杜甫": "中华书局2014年点校本《杜诗详注》",
        "庄子": "中华书局2012年点校本《庄子集释》",
        "王维": "中华书局1997年点校本《王维集校注》",
        "柳宗元": "中华书局1979年点校本《柳河东集》",
        "陆游": "人民文学出版社2008年版《剑南诗稿校注》",
        "辛弃疾": "中华书局2007年点校本《稼轩词编年笺注》",
        "陶渊明": "中华书局1979年点校本《陶渊明集》",
        "王勃": "中华书局1989年点校本《王子安集注》",
        "孔子": "中华书局1980年点校本《论语译注》",
        "王守仁": "上海古籍出版社1992年版《王阳明全集》",
        "纳兰性德": "上海古籍出版社1999年版《纳兰词笺注》",
        "李商隐": "中华书局1988年点校本《李商隐诗歌集解》",
        "柳永": "中华书局1984年点校本《乐章集校注》",
        "孟浩然": "中华书局1998年点校本《孟浩然诗集笺注》",
        "张九龄": "中华书局1990年版《张曲江集》",
        "马致远": "中华书局版《全元曲》",
        "白居易": "中华书局1979年点校本《白居易集》",
        "张继": "上海古籍出版社1986年版《全唐诗》"
    }

    # refine specifics for Su Shi
    sushi_edition_map = {
        "词": "中华书局2011年点校本《东坡词》",
        "诗": "中华书局1982年点校本《苏轼诗集》",
        "散文": "中华书局1986年点校本《苏轼文集》",
        "赋": "中华书局1986年点校本《苏轼文集》"
    }
    
    for item in seeds:
        # update concept_mapping
        new_mappings = []
        for cmap in item.get("concept_mapping", []):
            name = cmap.get("concept_name")
            cid = redirect_map.get(name)
            if not cid:
                # If not in redirect map, see if we can find it in concepts
                for c in concepts:
                    if c["name"] == name:
                        cid = c["concept_id"]
                        break
            if not cid:
                raise Exception(f"Concept mapping failed for: {name}")
                
            new_map = {
                "concept_id": cid,
                "relevance_score": cmap.get("relevance_score", 8)
            }
            new_mappings.append(new_map)
        item["concept_mapping"] = new_mappings
        
        # update edition
        c = item["content"]
        edition = c.get("edition")
        author = c.get("author_name")
        if edition and edition in ["中华书局版", "上海古籍出版社版", "人民文学出版社版"]:
            if author == "苏轼":
                tags = item.get("tags", [])
                genre = tags[0]["tag_name"] if tags else "词"
                c["edition"] = sushi_edition_map.get(genre, "中华书局2011年点校本《东坡词》")
            elif author in edition_map:
                c["edition"] = edition_map[author]
                
    with open(seeds_file, "w", encoding="utf-8") as f:
        json.dump(seeds, f, ensure_ascii=False, indent=2)
        
if __name__ == "__main__":
    main()
