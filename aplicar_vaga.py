import os
import json
from playwright.sync_api import sync_playwright
from google import genai

ARQUIVO_PERFIL = "perfil.json"
ARQUIVO_VAGAS = "vagas.json"

def carregar_json(caminho):
    with open(caminho, "r", encoding="utf-8") as f:
        return json.load(f)

def salvar_json(caminho, dados):
    with open(caminho, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)

def gerar_apresentacao(client, perfil, vaga):
    prompt = f"""
Escreva uma mensagem curta (4 a 5 linhas), direta e profissional em português para o campo "Por que você quer trabalhar aqui?" / apresentação na vaga abaixo.

Candidato: {perfil['nome']}
Formação: {perfil['formacao']}
Experiências: {' | '.join(perfil.get('experiencias_destaque', []))}
Skills: {', '.join(perfil.get('stack', []))}

Vaga: {vaga['titulo']} na empresa {vaga['empresa']}
Resumo da vaga: {vaga.get('resumo_ia', '')}
"""
    resp = client.models.generate_content(model="gemini-3.5-flash-lite", contents=prompt)
    return resp.text.strip()

def tentar_preencher(page, perfil):
    mapeamento = {
        'input[name*="name" i], input[name*="nome" i]': perfil["nome"],
        'input[type="email"], input[name*="email" i]': perfil["email"],
        'input[type="tel"], input[name*="phone" i], input[name*="telefone" i]': perfil["telefone"],
        'input[name*="linkedin" i]': perfil["linkedin"],
        'input[name*="city" i], input[name*="cidade" i]': perfil["cidade"],
    }
    for seletor, valor in mapeamento.items():
        if not valor:
            continue
        try:
            campo = page.locator(seletor).first
            if campo.count() > 0 and campo.is_visible():
                campo.fill(valor)
        except Exception:
            pass

def main():
    api_key = os.environ.get("GEMINI_API_KEY")
    client = genai.Client(api_key=api_key) if api_key else None
    perfil = carregar_json(ARQUIVO_PERFIL)
    vagas = carregar_json(ARQUIVO_VAGAS)

    novas = [v for v in vagas if v.get("status") == "nova"]
    if not novas:
        print("Nenhuma vaga nova para aplicar.")
        return

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        page = browser.new_page()

        for vaga in novas:
            print(f"\nAbrindo: {vaga['titulo']} — {vaga['empresa']}")
            print(f"Link: {vaga['link']}")
            page.goto(vaga["link"], wait_until="domcontentloaded", timeout=60000)
            tentar_preencher(page, perfil)

            if client:
                try:
                    texto = gerar_apresentacao(client, perfil, vaga)
                    vaga.setdefault("respostas_geradas", {})["apresentacao"] = texto
                    print("\n--- Sugestão de apresentação (copie se precisar) ---")
                    print(texto)
                    print("----------------------------------------------------")
                except Exception as e:
                    print(f"Erro ao gerar apresentação: {e}")

            opcao = input("\nRevise/finalize no navegador. Marcar como [a]plicada, [d]escartada, [p]ular ou [s]air? ").strip().lower()
            if opcao == "a":
                vaga["status"] = "aplicada"
            elif opcao == "d":
                vaga["status"] = "descartada"
            elif opcao == "s":
                break

            salvar_json(ARQUIVO_VAGAS, vagas)

        browser.close()
    print("Finalizado.")

if __name__ == "__main__":
    main()
