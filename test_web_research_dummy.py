"""Test script for the web research agent with a dummy match.

This script tests the WebResearchAgent (v2) with a mock LLM provider
to avoid needing actual API keys.
"""

import asyncio
import json
import logging
from typing import Any, Optional
from dataclasses import dataclass, field

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


# Mock LLM Provider
@dataclass
class MockLLMUsage:
    input_tokens: int = 100
    output_tokens: int = 200
    model: str = "mock-model"
    duration_seconds: float = 0.1
    cost_estimate_usd: float = 0.0


@dataclass
class MockLLMResponse:
    content: str
    usage: MockLLMUsage = field(default_factory=MockLLMUsage)


class MockLLMProvider:
    """Mock LLM provider that returns predefined responses for testing."""
    
    def __init__(self):
        self.call_count = 0
        self.responses = {
            "plan": self._get_plan_response(),
            "aggregate": self._get_aggregate_response(),
        }
    
    def _get_plan_response(self) -> str:
        """Return a mock research plan."""
        return json.dumps({
            "plan": [
                {
                    "site": "flashscore.com",
                    "url": "https://www.flashscore.com/match/team-a-vs-team-b",
                    "donnees_attendues": "odds 1X2, Over/Under, BTTS"
                },
                {
                    "site": "transfermarkt.com",
                    "url": "https://www.transfermarkt.com/team-a-vs-team-b",
                    "donnees_attendues": "compositions probables, absences, blessures"
                },
                {
                    "site": "google_news",
                    "url": "https://news.google.com/search?q=Team+A+vs+Team+B+match+preview",
                    "donnees_attendues": "actualites, enjeu, meteo, forme"
                }
            ],
            "note": "Pour ce match de test, FlashScore, Transfermarkt et Google News sont les sources les plus pertinentes."
        })
    
    def _get_aggregate_response(self) -> str:
        """Return a mock aggregation response with structured odds including combined markets."""
        return json.dumps({
            "resume": "Team A affronte Team B dans un match de Test League. Team A est favori à domicile avec une forme récente solide (3 victoires sur 5). Team B a des difficultés à l'extérieur. L'enjeu est modéré pour les deux équipes en milieu de classement. Aucun absent majeur signalé. Météo prévue clémente.",
            "enjeu": "Match de milieu de classement en Test League, enjeu modéré pour les deux équipes",
            "risque_rotation": "faible",
            "note_odds": "Cotes estimées basées sur la forme à domicile de Team A et les difficultés à l'extérieur de Team B",
            "odds": [
                {
                    "bookmaker": "Standard",
                    "marche": "1X2",
                    "periode": "fin_de_match",
                    "selections": {"1": 1.65, "X": 3.80, "2": 5.20}
                },
                {
                    "bookmaker": "Standard",
                    "marche": "total_buts",
                    "periode": "fin_de_match",
                    "cible": "Over 2.5",
                    "selections": {"Over 2.5": 1.85, "Under 2.5": 1.95}
                },
                {
                    "bookmaker": "Standard",
                    "marche": "btts",
                    "periode": "fin_de_match",
                    "selections": {"BTTS_Oui": 1.75, "BTTS_Non": 2.05}
                },
                {
                    "bookmaker": "Standard",
                    "marche": "double_chance",
                    "periode": "fin_de_match",
                    "selections": {"1X": 1.15, "12": 1.28, "X2": 2.30}
                },
                {
                    "bookmaker": "Standard",
                    "marche": "1x2_1up",
                    "periode": "fin_de_match",
                    "selections": {"1": 2.10, "X": 15.0, "2": 3.20}
                },
                {
                    "bookmaker": "Standard",
                    "marche": "mi_temps_fin_match",
                    "periode": "fin_de_match",
                    "selections": {"1/1": 2.20, "1/X": 15.0, "1/2": 28.0, "X/1": 4.50, "X/X": 4.80, "X/2": 10.0, "2/1": 25.0, "2/X": 14.0, "2/2": 3.10}
                },
                {
                    "bookmaker": "Standard",
                    "marche": "1x2",
                    "periode": "1ere_mi_temps",
                    "selections": {"1": 1.85, "X": 2.10, "2": 4.20}
                },
                {
                    "bookmaker": "Standard",
                    "marche": "total_buts",
                    "periode": "1ere_mi_temps",
                    "cible": "Over 0.5",
                    "selections": {"Over 0.5": 1.45, "Under 0.5": 2.60}
                },
                {
                    "bookmaker": "Standard",
                    "marche": "periode_la_plus_prolifique",
                    "periode": "fin_de_match",
                    "selections": {"1ere_mi_temps": 2.80, "2eme_mi_temps": 1.65, "egalite": 3.20}
                },
                {
                    "bookmaker": "Standard",
                    "marche": "1x2_et_total_buts",
                    "periode": "fin_de_match",
                    "cible": "1_Over_2.5",
                    "selections": {"1_Over_2.5": 2.40, "1_Under_2.5": 3.20, "X_Over_2.5": 7.50, "X_Under_2.5": 5.80, "2_Over_2.5": 11.0, "2_Under_2.5": 8.50}
                },
                {
                    "bookmaker": "Standard",
                    "marche": "double_chance_et_btts",
                    "periode": "fin_de_match",
                    "selections": {"1X_Oui": 2.10, "1X_Non": 1.65, "12_Oui": 1.85, "12_Non": 1.80, "X2_Oui": 3.80, "X2_Non": 1.25}
                },
                {
                    "bookmaker": "Standard",
                    "marche": "cages_inviolees",
                    "periode": "fin_de_match",
                    "cible": "equipe_domicile",
                    "selections": {"Oui": 2.20, "Non": 1.60}
                },
                {
                    "bookmaker": "Standard",
                    "marche": "cages_inviolees",
                    "periode": "fin_de_match",
                    "cible": "equipe_exterieur",
                    "selections": {"Oui": 3.50, "Non": 1.28}
                },
                {
                    "bookmaker": "Standard",
                    "marche": "double_chance",
                    "periode": "1ere_mi_temps",
                    "selections": {"1X": 1.25, "12": 1.30, "X2": 2.10}
                },
                {
                    "bookmaker": "Standard",
                    "marche": "remporte_au_moins_une_periode",
                    "periode": "fin_de_match",
                    "cible": "equipe_domicile",
                    "selections": {"Oui": 1.35, "Non": 3.10}
                },
                {
                    "bookmaker": "Standard",
                    "marche": "remporte_les_deux_periodes",
                    "periode": "fin_de_match",
                    "cible": "equipe_domicile",
                    "selections": {"Oui": 2.80, "Non": 1.40}
                },
                {
                    "bookmaker": "Standard",
                    "marche": "1x2_et_btts",
                    "periode": "fin_de_match",
                    "cible": "1_Oui",
                    "selections": {"1_Oui": 2.60, "1_Non": 2.10, "X_Oui": 6.50, "X_Non": 5.20, "2_Oui": 9.50, "2_Non": 7.80}
                },
                {
                    "bookmaker": "Standard",
                    "marche": "double_chance_et_total_buts",
                    "periode": "fin_de_match",
                    "cible": "1X_Over_2.5",
                    "selections": {"1X_Over_2.5": 1.95, "1X_Under_2.5": 1.75, "12_Over_2.5": 1.65, "12_Under_2.5": 2.10, "X2_Over_2.5": 4.20, "X2_Under_2.5": 3.10}
                }
            ]
        })
    
    async def generate_text(
        self,
        system_prompt: str,
        user_message: str,
        *,
        model: Optional[str] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
    ) -> MockLLMResponse:
        """Mock generate_text that returns predefined responses based on the prompt."""
        self.call_count += 1
        logger.info(f"Mock LLM call #{self.call_count}")
        
        # Determine which response to return based on the prompt content
        if "plan" in user_message.lower() or "identifie les meilleures sources" in user_message.lower():
            content = self.responses["plan"]
        elif "synthetise" in user_message.lower() or "agregation" in system_prompt.lower():
            content = self.responses["aggregate"]
        else:
            content = json.dumps({"error": "Unknown prompt type"})
        
        return MockLLMResponse(
            content=content,
            usage=MockLLMUsage()
        )
    
    async def generate_vision(
        self,
        system_prompt: str,
        user_text: str,
        images: list,
        *,
        model: Optional[str] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
    ) -> MockLLMResponse:
        """Mock vision - not used in this test."""
        return MockLLMResponse(
            content="Mock vision response",
            usage=MockLLMUsage()
        )


# Now import and test the actual WebResearchAgent
async def test_web_research_agent():
    """Test the WebResearchAgent with a dummy match."""
    
    # Import the agent
    import sys
    sys.path.insert(0, 'le-parieur-de-luxe-agent')
    
    from agents.web_research_v2 import WebResearchAgent, WebResearchResult
    
    # Create mock provider
    mock_provider = MockLLMProvider()
    
    # Create agent with mock provider
    agent = WebResearchAgent()
    agent._provider = mock_provider
    
    # Test with dummy match
    print("=" * 60)
    print("TEST: WebResearchAgent (v2) with dummy match")
    print("=" * 60)
    print("\nMatch: Team A vs Team B (Test League)")
    print("-" * 60)
    
    try:
        # Create a result object
        result = WebResearchResult(
            match_name="Team A vs Team B",
            competition="Test League"
        )
        
        # Test the planning phase (using the fixed async _plan_research method)
        print("\n📋 Testing research plan generation...")
        ctx = agent._get_competition_context("Test League")
        plan = await agent._plan_research("Team A", "Team B", "Test League", ctx, None)
        
        print(f"\n✅ Research plan generated successfully!")
        print(f"\n📋 Plan ({len(plan)} sources):")
        for i, item in enumerate(plan, 1):
            print(f"  {i}. {item.get('site', 'N/A')}: {item.get('donnees_attendues', 'N/A')}")
            print(f"     URL: {item.get('url', 'N/A')}")
        
        # Test aggregation with mock data
        result.actualites = [
            "Team A en bonne forme à domicile avec 3 victoires sur 5",
            "Team B a des difficultés à l'extérieur",
            "Aucun absent majeur signalé pour les deux équipes"
        ]
        result.sources_visitees = ["flashscore.com", "transfermarkt.com", "google_news"]
        
        print("\n🔄 Testing aggregation phase...")
        summary = await agent._aggregate_results(result, "Team A", "Team B", "Test League")
        
        print(f"\n📝 Summary: {summary}")
        print(f"\n🎯 Enjeu: {result.enjeu}")
        print(f"🔄 Risque rotation: {result.risque_rotation}")
        print(f"\n💰 Cotes structurées ({len(result.odds)} marchés):")
        for odd in result.odds:
            print(f"  - {odd.marche}" + (f" ({odd.cible})" if odd.cible else "") + f": {odd.selections}")
        
        # Test conversion to analyst context
        print("\n" + "=" * 60)
        print("CONVERSION TO ANALYST CONTEXT")
        print("=" * 60)
        context = agent.to_analyst_context(result)
        print(json.dumps(context, indent=2, ensure_ascii=False))
        
        print(f"\n✅ Total LLM calls: {mock_provider.call_count}")
        return True
        
    except Exception as e:
        print(f"\n❌ Error during research: {e}")
        import traceback
        traceback.print_exc()
        return False


async def main():
    """Run all tests."""
    print("\n" + "🧪" * 30)
    print("TESTING WEB RESEARCH AGENT (v2) WITH DUMMY MATCH")
    print("🧪" * 30)
    
    # Test v2 agent
    success_v2 = await test_web_research_agent()
    
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    print(f"WebResearchAgent v2: {'✅ PASSED' if success_v2 else '❌ FAILED'}")
    
    if success_v2:
        print("\n🎉 Test passed!")
    else:
        print("\n⚠️ Test failed.")


if __name__ == "__main__":
    asyncio.run(main())