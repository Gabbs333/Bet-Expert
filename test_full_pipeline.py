"""Test complet du pipeline Le Parieur de Luxe — de l'image au coupon."""
import asyncio, logging, json, sys
from dotenv import load_dotenv
load_dotenv('.env')

logging.basicConfig(level=logging.INFO, format='%(name)s:%(levelname)s: %(message)s')
logger = logging.getLogger('test_pipeline')

from orchestrator.scheduler import Orchestrator
from config.loader import Config

async def test_full_pipeline():
    config = Config()
    orch = Orchestrator(config)
    
    # Étape 1 : Extraction depuis image
    print("\n" + "="*60)
    print("ÉTAPE 1 : Extraction vision depuis sample_bet.jpeg")
    print("="*60)
    image_path = "tests/fixtures/sample_bet.jpeg"
    result = await orch.process_captures(
        [image_path], cycle_id="test-pipeline", extract_only=True
    )
    
    matches = result.matches
    print(f"Matchs extraits : {len(matches)}")
    for m in matches:
        print(f"  - {m.equipe_domicile_brut} vs {m.equipe_exterieur_brut} ({m.competition_brut})")
    
    if not matches:
        print("Aucun match extrait. Arrêt.")
        return
    
    # Étape 2 : Enrichissement + Web Research + Analyse
    print("\n" + "="*60)
    print("ÉTAPE 2 : Enrichissement + Web Research + Analyse")
    print("="*60)
    
    for match in matches:
        dom = match.equipe_domicile_brut
        ext = match.equipe_exterieur_brut
        comp = match.competition_brut or ""
        match_name = f"{dom} vs {ext}"
        
        print(f"\n--- Match: {match_name} ---")
        
        # Enrichissement
        try:
            enriched = await orch.enrichment_agent.enrich_match_full(
                equipe_domicile=dom, equipe_exterieur=ext, competition=comp
            )
            analyst_input = enriched.to_analyst_input()
            print(f"  Enrichissement OK: source={enriched.source}")
        except Exception as e:
            print(f"  Enrichissement échec: {e}")
            analyst_input = {"equipe_domicile": dom, "equipe_exterieur": ext, "competition": comp}
        
        # Web Research
        try:
            web_result = await orch.web_research.research(
                equipe_domicile=dom, equipe_exterieur=ext, competition=comp,
                existing_data=analyst_input
            )
            if web_result and web_result.sources_visitees:
                web_context = orch.web_research.to_analyst_context(web_result)
                analyst_input["recherche_web"] = web_context
                print(f"  Web Research OK: {len(web_result.sources_visitees)} sources, {len(web_result.actualites)} actus, {len(web_result.odds)} marchés")
            else:
                print(f"  Web Research: aucune donnée exploitable")
        except Exception as e:
            print(f"  Web Research échec: {e}")
        
        # Analyse 1X2
        try:
            result_1x2 = await orch.analyste_1x2.analyze(analyst_input)
            print(f"  Analyse 1X2 OK: {result_1x2.probabilites.victoire_domicile:.0%}/{result_1x2.probabilites.nul:.0%}/{result_1x2.probabilites.victoire_exterieur:.0%} (confiance={result_1x2.niveau_confiance})")
        except Exception as e:
            print(f"  Analyse 1X2 échec: {e}")
            result_1x2 = None
        
        # Analyse multi-marchés
        try:
            dense = await orch.analyste_multi.analyze_dense(analyst_input)
            print(f"  Analyse Multi OK: {len(dense.estimations)} estimations")
        except Exception as e:
            print(f"  Analyse Multi échec: {e}")
            dense = None
    
    print("\n" + "="*60)
    print("ÉTAPE 3 : Coupon Builder (test des données web)")
    print("="*60)
    
    # Tester directement avec les données web pour Arsenal-Liverpool  
    print("\nTest Coupon Builder avec données web pour Arsenal vs Liverpool...")
    web_agent = orch.web_research
    web_result = await web_agent.research('Arsenal', 'Liverpool', 'Premier League')
    web_ctx = web_agent.to_analyst_context(web_result)
    
    # Créer des opportunités à partir des cotes web
    from comparator.value_calculator import Opportunity
    opportunities = []
    for odd_group in web_ctx.get("odds_web", []):
        for sel_name, sel_cote in odd_group.get("selections", {}).items():
            # Ignorer les marchés exotiques
            marche = odd_group.get("marche", "")
            if any(x in marche.lower() for x in ['combine', 'periode', 'mi_temps', 'prolifique', 'exact']):
                continue
            opportunities.append(Opportunity(
                match_id="Arsenal vs Liverpool",
                marche=marche,
                selection=sel_name,
                cible=odd_group.get("cible"),
                cote=sel_cote,
                probabilite_estimee=0.5,
                probabilite_implicite=1.0/sel_cote if sel_cote > 0 else 0.5,
                value=(0.5*sel_cote)-1,
                niveau_confiance_analyse="moyen",
                niveau_confiance_extraction="eleve",
            ))
    
    print(f"Opportunités créées depuis le web : {len(opportunities)}")
    
    # Coupon Builder déterministe
    coupons_det = orch.coupon_builder.build(opportunities, {"Arsenal vs Liverpool": "Premier League"})
    print(f"Coupons déterministes : {len(coupons_det)}")
    for c in coupons_det:
        print(f"  [{c.profil_risque}] cote={c.cote_combinee:.2f}, proba={c.probabilite_combinee:.4f}, value={c.value_coupon:.4f}, sél={len(c.selections)}")
        for s in c.selections:
            print(f"    - {s.marche}/{s.selection} @{s.cote} ({s.cible or ''})")
    
    print("\n" + "="*60)
    print("PIPELINE COMPLET — TEST TERMINÉ")
    print("="*60)

if __name__ == "__main__":
    asyncio.run(test_full_pipeline())
