import json
import uuid
import os

class SeedGenerator:
    def __init__(self, concept_file="concept.json"):
        self.concept_file = concept_file
        self.concepts = self._load_concepts()
        self.concept_ids = {c["concept_id"]: c for c in self.concepts}
        self.items = []
        self.proposals = []

    def _load_concepts(self):
        if not os.path.exists(self.concept_file):
            return []
        with open(self.concept_file, "r", encoding="utf-8") as f:
            return json.load(f)

    def propose_new_concept(self, name, explanation, weight):
        proposal = {
            "name": name,
            "explanation": explanation,
            "weight": weight
        }
        self.proposals.append(proposal)
        print(f"Proposed new concept '{name}' added to queue. Awaiting manual approval.")

    def add_item(self, idx, granularity, text, author, era, civ, orig_lang, trans, edition, source_title, auth_lvl, orig_unc, stand_ok, bg_know, cur_note, ext_src, tags, concept_mappings):
        """
        concept_mappings should be a list of dicts: [{"concept_id": "concept_xxx", "relevance_score": 8}]
        """
        # Validate concept IDs
        for cmap in concept_mappings:
            cid = cmap.get("concept_id")
            if cid not in self.concept_ids:
                raise ValueError(f"Concept ID '{cid}' does not exist in {self.concept_file}. Propose it first and wait for approval.")
        
        item = {
            "content": {
                "id": f"c{idx:04d}-{str(uuid.uuid4())[:8]}",
                "text": text,
                "granularity": granularity,
                "char_count": len(text),
                "author_name": author,
                "era": era,
                "civilization": civ,
                "original_language": orig_lang,
                "translator": trans,
                "edition": edition,
                "source_id": None,
                "source_title": source_title,
                "authority_level": auth_lvl,
                "origin_uncertain": orig_unc,
                "standalone_ok": stand_ok,
                "background_knowledge": bg_know,
                "curator_note": cur_note,
                "external_source": ext_src,
                "last_pushed_at": None,
                "view_count": 0,
                "favorite_count": 0
            },
            "tags": tags,
            "concept_mapping": concept_mappings
        }
        self.items.append(item)

    def save_items(self, output_file="data/seeds/wisdom_seed_batch_new.json"):
        if not self.items:
            print("No items to save.")
            return
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(self.items, f, ensure_ascii=False, indent=2)
        print(f"Saved {len(self.items)} items to {output_file}.")

    def save_proposals(self, output_file="new_concept_proposals.json"):
        if not self.proposals:
            print("No proposals to save.")
            return
        # Merge with existing proposals if file exists
        if os.path.exists(output_file):
            with open(output_file, "r", encoding="utf-8") as f:
                existing = json.load(f)
            existing.extend(self.proposals)
        else:
            existing = self.proposals
            
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(existing, f, ensure_ascii=False, indent=2)
        print(f"Saved {len(self.proposals)} new concept proposals to {output_file}.")

if __name__ == "__main__":
    generator = SeedGenerator("concept.json")
    
    # Example usage (uncomment to test proposing a new concept):
    # generator.propose_new_concept("新时代", "面对新时代的变化保持敏锐。", 5)
    # generator.save_proposals()
    
    # In production, seeds would be added like this:
    # generator.add_item(...)
    # generator.save_items()
    pass
