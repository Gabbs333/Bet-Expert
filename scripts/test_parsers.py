# coding: utf-8
"""Test des parseurs d'extraction — validation sans appel API."""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents.extraction_vision import VisionExtractionAgent


class MockConfig:
    def get(self, *args, **kwargs):
        return kwargs.get("default")

class MockProvider:
    def __init__(self):
        self.default_model = "mock"
        self.vision_model = "mock"
        self.max_tokens = 4096
        self.temperature = 0.0
        self.max_retries = 1
        self.timeout = 60
        self.backoff_base = 2
    async def generate_text(self, **kw):
        from config.llm_provider import LLMResponse
        return LLMResponse(content="", model="mock")
    async def generate_vision(self, **kw):
        from config.llm_provider import LLMResponse
        return LLMResponse(content="", model="mock")


def test_parse_raw_lines():
    print("=== Test _parse_raw_lines ===")
    # Need to bypass BaseAgent.__init__ which tries to load config
    import agents.base
    orig_init = agents.base.BaseAgent.__init__
    def mock_init(self, provider, version="0.1.0"):
        self.provider = provider
        self.version = version
    agents.base.BaseAgent.__init__ = mock_init

    agent = VisionExtractionAgent(MockProvider())

    # Test 1: JSON valide avec competition_line et datetime_line
    raw_json = """{
  "raw_lines": [
    {"text": "Premier League", "role": "competition_line"},
    {"text": "Arsenal vs Chelsea", "role": "match_header"},
    {"text": "Aujourd'hui, 19:45", "role": "datetime_line"},
    {"text": "1X2 et Plus de/Moins de", "role": "market_header"},
    {"text": "Plus de 1.5: 1.40 | 7.49 | 14.12", "role": "market_line"},
    {"text": "Moins de 1.5: 7.47 | 17.59 | 25.89", "role": "market_line"}
  ]
}"""
    result = agent._parse_raw_lines(raw_json)
    assert result is not None, "Parsing failed"
    assert len(result.raw_lines) == 6, f"Expected 6, got {len(result.raw_lines)}"
    roles = [rl.role for rl in result.raw_lines]
    assert "competition_line" in roles, f"Missing competition_line in {roles}"
    assert "datetime_line" in roles, f"Missing datetime_line in {roles}"
    print(f"  OK: {len(result.raw_lines)} lines parsed with correct roles")

    # Test 2: JSON dans un bloc markdown ```
    raw_md = """\`\`\`json
{
  "raw_lines": [
    {"text": "La Liga", "role": "competition_line"},
    {"text": "Barcelone vs Real Madrid", "role": "match_header"}
  ]
}
\`\`\`"""
    result = agent._parse_raw_lines(raw_md)
    assert result is not None, "Markdown parsing failed"
    assert len(result.raw_lines) == 2
    print(f"  OK: markdown block parsed: {len(result.raw_lines)} lines")

    # Test 3: Anciens roles info_line/stake_line ignores silencieusement
    raw_old = """{
  "raw_lines": [
    {"text": "test", "role": "info_line"},
    {"text": "test2", "role": "stake_line"}
  ]
}"""
    result = agent._parse_raw_lines(raw_old)
    assert result is None, f"Old roles should return None, got {result}"
    print(f"  OK: old roles (info_line, stake_line) silently ignored, returns None")

    agents.base.BaseAgent.__init__ = orig_init


def test_legacy_parsers():
    print("\n=== Test legacy parsers ===")
    import agents.base
    orig_init = agents.base.BaseAgent.__init__
    agents.base.BaseAgent.__init__ = lambda self, provider, version="0.1.0": setattr(self, "provider", provider) or setattr(self, "version", version)
    agent = VisionExtractionAgent(MockProvider())

    # Grid parser
    legacy_input = "MATCH: Arsenal vs Chelsea\nSECTION: 1X2 et Plus de/Moins de\nCOLONNES: 1 | X | 2\nLigne 1 (Plus de 1.5): 1.40 | 7.49 | 14.12\nLigne 2 (Moins de 1.5): 7.47 | 17.59 | 25.89"
    items = agent._parse_canonical(legacy_input)
    assert len(items) >= 1, f"Grid parser returned {len(items)}"
    for it in items:
        assert it.equipe_domicile_texte_brut == "arsenal"
        assert 1.01 <= it.cote_extraite <= 100.0
    print(f"  OK: grid parser: {len(items)} items")

    # JSON parser
    legacy_json = '[{"match": "Arsenal vs Chelsea", "marche": "1X2", "selection": "1", "cote": 1.85}]'
    items = agent._parse_canonical(legacy_json)
    assert len(items) == 1
    assert items[0].selection == "1"
    print(f"  OK: JSON parser: {len(items)} items")

    agents.base.BaseAgent.__init__ = orig_init


if __name__ == "__main__":
    test_parse_raw_lines()
    test_legacy_parsers()
    print("\n=== All parser tests passed! ===")
