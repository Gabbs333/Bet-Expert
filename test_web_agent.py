import asyncio
import logging
from agents.web_research_v2 import WebResearchAgent
from config.llm_provider import get_llm_provider
from config.loader import Config

logging.basicConfig(level=logging.INFO)

async def test():
    config = Config()
    provider = get_llm_provider(config)
    agent = WebResearchAgent(provider)
    
    print('--- Test Recherche : PSG vs Monaco (Ligue 1) ---')
    result1 = await agent.research('Paris Saint-Germain', 'Monaco', 'Ligue 1')
    print(f'Résumé: {result1.note_resume[:100]}...')
    print(f'Sources: {result1.sources_visitees}')
    
    print('\n--- Test Recherche : Arsenal vs Liverpool (Premier League) ---')
    result2 = await agent.research('Arsenal', 'Liverpool', 'Premier League')
    print(f'Résumé: {result2.note_resume[:100]}...')
    print(f'Sources: {result2.sources_visitees}')

if __name__ == "__main__":
    asyncio.run(test())
