import json
import os

CONTROLLED_TAGS_TYPE = ["体裁", "情感基调", "主题", "风格"]
CONTROLLED_GENRES = ["诗", "词", "曲", "赋", "骈文", "散文", "雅言警句", "戏曲唱词", "歌词", "对联", "禅偈", "语录体", "笔记体", "蒙学读物", "白话小说节选", "书信体"]
CONTROLLED_EMOTIONS = ["豁达", "释然", "欣然", "温情", "闲适", "希望", "从容", "知足", "平静", "哲思", "独处", "苍凉", "孤独", "思念", "惆怅", "愤懑", "感伤", "遗憾", "无奈"]
CONTROLLED_SUBJECTS = ["离别", "羁旅", "归隐", "思乡", "爱情", "山水", "治学", "岁时", "成长", "挫折", "自省", "家国情怀", "友情", "无常", "日常"]
CONTROLLED_STYLES = ["冲淡", "纤秾", "沉著", "高古", "典雅", "绮丽", "自然", "含蓄", "豪放", "婉约", "直白", "沉郁"]
VALENCE_MAP = {
    "豁达": 1, "释然": 1, "欣然": 1, "温情": 1, "闲适": 1, "希望": 1, "从容": 1, "知足": 1,
    "平静": 0, "哲思": 0, "独处": 0,
    "苍凉": -1, "孤独": -1, "思念": -1, "惆怅": -1, "愤懑": -1, "感伤": -1, "遗憾": -1, "无奈": -1
}

CONTROLLED_CIVILIZATIONS = ["中国", "希腊罗马", "欧洲", "南亚", "中东", "拉美", "其他"]
CONTROLLED_AUTHORITY = ["L1", "L2", "L3"]

import argparse
import glob

def validate_file(file_path, valid_concept_ids):
    with open(file_path, "r", encoding="utf-8") as f:
        data = json.load(f)
        
    errors = []
    
    granularity_dist = {"seed": 0, "work": 0, "fragment": 0, "essay": 0, "book": 0}
    valence_dist = {1: 0, 0: 0, -1: 0}
    civ_dist = {}

    for idx, item in enumerate(data):
        c = item["content"]
        granularity = c.get("granularity")

        # granularity 枚举校验
        if granularity not in ["seed", "fragment", "work", "essay", "book"]:
            errors.append(f"Item {idx}: Invalid granularity '{granularity}'")

        # book 类型的文本长度校验
        text = c.get("text", "")
        if granularity == "book" and len(text) > 100:
            errors.append(f"Item {idx}: Text length {len(text)} violates book constraint (<= 100)")

        granularity_dist[granularity] = granularity_dist.get(granularity, 0) + 1
        civ = c.get("civilization")
        civ_dist[civ] = civ_dist.get(civ, 0) + 1
        
        # 1. 字段完整性
        required_fields = ["id", "text", "granularity", "char_count", "civilization", "authority_level", "origin_uncertain"]
        for field in required_fields:
            if field not in c or c[field] is None:
                errors.append(f"Item {idx}: Missing required field {field}")
        
        # 翻译字段依赖
        if bool(c.get("original_language")) != bool(c.get("translator")):
            errors.append(f"Item {idx}: original_language and translator must be both present or both absent")

        # civilization 枚举
        if civ and civ not in CONTROLLED_CIVILIZATIONS:
            errors.append(f"Item {idx}: Invalid civilization {civ}")
            
        # authority_level 枚举
        auth = c.get("authority_level")
        if auth and auth not in CONTROLLED_AUTHORITY:
            errors.append(f"Item {idx}: Invalid authority_level {auth}")
            
        # 强制不确定性校验
        edition = c.get("edition", "")
        translator = c.get("translator", "")
        author_name = c.get("author_name", "")
        if auth == "L3" or edition == "版本未核实" or translator == "译者不详" or author_name == "佚名" or not author_name:
            if not c.get("origin_uncertain"):
                errors.append(f"Item {idx}: origin_uncertain must be True when authority_level is L3, edition is '版本未核实', translator is '译者不详', or author_name is missing/佚名")

        if not c.get("curator_note"):
            errors.append(f"Item {idx}: curator_note is missing")
        else:
            cn_len = len(c["curator_note"])
            if granularity in ["seed", "fragment", "work"]:
                if cn_len < 30 or cn_len > 80:
                    errors.append(f"Item {idx}: curator_note length {cn_len} violates {granularity} constraint (30-80)")
            elif granularity == "essay":
                if cn_len < 80 or cn_len > 150:
                    errors.append(f"Item {idx}: curator_note length {cn_len} violates essay constraint (80-150)")
            elif granularity == "book":
                if cn_len < 100 or cn_len > 250:
                    errors.append(f"Item {idx}: curator_note length {cn_len} violates book constraint (100-250)")

        # 2. Tag 校验
        tags = item.get("tags", [])
        genres, emotions, subjects = 0, 0, 0
        item_valence = None
        for tag in tags:
            name = tag.get("tag_name")
            ttype = tag.get("tag_type")
            if ttype not in CONTROLLED_TAGS_TYPE:
                errors.append(f"Item {idx}: Invalid tag_type {ttype}")
            if ttype == "体裁":
                genres += 1
                if name not in CONTROLLED_GENRES: errors.append(f"Item {idx}: Invalid genre tag {name}")
            elif ttype == "情感基调":
                emotions += 1
                if name not in CONTROLLED_EMOTIONS: errors.append(f"Item {idx}: Invalid emotion tag {name}")
                if tag.get("valence") != VALENCE_MAP.get(name): errors.append(f"Item {idx}: Invalid valence for {name}")
                if item_valence is None:
                    item_valence = tag.get("valence")
            elif ttype == "主题":
                subjects += 1
                if name not in CONTROLLED_SUBJECTS: errors.append(f"Item {idx}: Invalid subject tag {name}")
            elif ttype == "风格":
                if name not in CONTROLLED_STYLES: errors.append(f"Item {idx}: Invalid style tag {name}")
        
        if genres < 1: errors.append(f"Item {idx}: Missing genre tag")
        if not (1 <= emotions <= 3): errors.append(f"Item {idx}: Emotion tags count {emotions} not in 1-3")
        if not (1 <= subjects <= 3): errors.append(f"Item {idx}: Subject tags count {subjects} not in 1-3")
        
        if item_valence is not None:
            valence_dist[item_valence] += 1
            
        # 3. Concept 校验
        concepts_mapping = item.get("concept_mapping", [])
        for cmap in concepts_mapping:
            cid = cmap.get("concept_id")
            if not cid or cid not in valid_concept_ids:
                errors.append(f"Item {idx}: Invalid or unknown concept_id '{cid}'")
            if "weight" in cmap or "explanation" in cmap:
                errors.append(f"Item {idx}: concept_mapping should not contain weight or explanation")

    print(f"\n--- Validating {file_path} ---")
    if errors:
        print("Validation Failed:")
        for err in errors:
            print(err)
    else:
        print("Validation Passed Successfully!")
        print("--- Distribution Summary ---")
        print(f"Total Items: {len(data)}")
        print(f"Granularity: {granularity_dist}")
        print(f"Valence (Primary): {valence_dist}")
        print(f"Civilization: {civ_dist}")
    return len(errors) == 0

def main():
    parser = argparse.ArgumentParser(description="Validate wisdom seed JSON files.")
    parser.add_argument("file_paths", nargs="*", help="Path(s) to the JSON file(s) to validate.")
    args = parser.parse_args()

    concept_path = "concept.json"
    if not os.path.exists(concept_path):
        concept_path = os.path.join(os.path.dirname(__file__), "..", "concept.json")

    with open(concept_path, "r", encoding="utf-8") as f:
        concepts = json.load(f)
        valid_concept_ids = {c["concept_id"] for c in concepts}

    files_to_validate = args.file_paths
    if not files_to_validate:
        # Default to all wisdom_seed_batch_*.json in data/seeds/
        seeds_dir = "data/seeds"
        if not os.path.exists(seeds_dir):
            seeds_dir = os.path.join(os.path.dirname(__file__), "..", "data", "seeds")
        files_to_validate = glob.glob(os.path.join(seeds_dir, "wisdom_seed_batch_*.json"))

    if not files_to_validate:
        print("No files found to validate.")
        return

    all_passed = True
    for file_path in files_to_validate:
        if not validate_file(file_path, valid_concept_ids):
            all_passed = False

    if not all_passed:
        exit(1)

if __name__ == "__main__":
    main()
