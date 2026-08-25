import json

def main():
    file_path = "data/seeds/wisdom_seed_batch_01.json"
    with open(file_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    fixed_count = 0
    for item in data:
        c = item["content"]
        edition = c.get("edition", "")
        translator = c.get("translator", "")
        
        needs_uncertain = False
        if edition == "版本未核实" or translator == "译者不详":
            needs_uncertain = True
            
        if needs_uncertain and not c.get("origin_uncertain", False):
            print(f"Fixing item {c['id']} (author: {c.get('author_name')}): setting origin_uncertain to True.")
            c["origin_uncertain"] = True
            fixed_count += 1
            
    if fixed_count > 0:
        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print(f"Fixed {fixed_count} records.")
    else:
        print("No records needed fixing.")

if __name__ == "__main__":
    main()
