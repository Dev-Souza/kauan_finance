import os
import re
from flask import Flask, request
from twilio.twiml.messaging_response import MessagingResponse
from twilio.rest import Client
import gspread
from google.cloud import vision
from dotenv import load_dotenv
import requests

# Carrega as variáveis de ambiente do arquivo .env
load_dotenv()

# --- Configurações ---
app = Flask(__name__)

# Configurações da Twilio
twilio_account_sid = os.getenv('TWILIO_ACCOUNT_SID')
twilio_auth_token = os.getenv('TWILIO_AUTH_TOKEN')
twilio_client = Client(twilio_account_sid, twilio_auth_token)

# Configurações do Google Cloud (a biblioteca 'vision' usa a variável de ambiente automaticamente)
# Certifique-se que a variável GOOGLE_APPLICATION_CREDENTIALS está definida no .env
vision_client = vision.ImageAnnotatorClient()

# Configurações do Google Sheets
gc = gspread.service_account(filename=os.getenv('GOOGLE_APPLICATION_CREDENTIALS'))
# Abra a planilha pelo nome e a aba pela aba
sh = gc.open("kauan_finance").sheet1

# --- Funções Auxiliares ---

# Em app.py, substitua a função extrair_texto_da_imagem

def extrair_texto_da_imagem(url_imagem):
    """Usa o Google Vision AI para extrair texto de uma imagem, baixando-a primeiro com autenticação."""
    try:
        # Passo 1: Baixar o conteúdo da imagem da URL USANDO AUTENTICAÇÃO
        response_imagem = requests.get(
            url_imagem, 
            auth=(twilio_account_sid, twilio_auth_token) # <-- AQUI ESTÁ A CORREÇÃO
        )
        
        response_imagem.raise_for_status()  # Lança um erro se o download falhar
        conteudo_imagem = response_imagem.content

        # Passo 2: Enviar o conteúdo da imagem para a API Vision
        image = vision.Image(content=conteudo_imagem)
        response = vision_client.text_detection(image=image)
        
        if response.error.message:
            raise Exception(f"API Vision Error: {response.error.message}")

        texts = response.text_annotations
        return texts[0].description if texts else None
        
    except Exception as e:
        print(f"### ERRO DETALHADO NO OCR ###\n{e}\n############################")
        return None

def extrair_informacoes_do_texto(texto_completo):
    """
    Analisa o texto bruto do OCR para encontrar o valor e a data.
    Versão melhorada para funcionar com notas fiscais E comprovantes de PIX.
    """
    valor = None
    data = None
    
    # --- Nova Regex para Valor (Mais Flexível) ---
    # Procura por "R$" seguido de um número, OU um número grande que pareça ser o valor principal.
    # Prioriza valores que estão próximos de palavras como "Valor", "Total", "Pagamento".
    padrao_valor = re.compile(r'(?:VALOR|TOTAL|PAGO)\s*R?\$\s*([\d.,]+)|R?\$\s*([\d.,]+)', re.IGNORECASE)
    
    matches = padrao_valor.finditer(texto_completo)
    
    maior_valor = 0
    for match in matches:
        # O valor pode estar no grupo 1 ou 2, dependendo do que a regex encontrou
        valor_str = match.group(1) or match.group(2)
        if valor_str:
            valor_atual = float(valor_str.replace('.', '').replace(',', '.'))
            if valor_atual > maior_valor:
                maior_valor = valor_atual
                
    if maior_valor > 0:
        valor = maior_valor

    # --- Lógica da Data (pode ser mantida) ---
    match_data = re.search(r'(\d{2}/\d{2}/\d{4})', texto_completo)
    if match_data:
        data = match_data.group(1)
        
    return valor, data

def salvar_na_planilha(data, descricao, valor):
    """Adiciona uma nova linha na planilha do Google Sheets."""
    try:
        # Formato da linha: [Data, Descrição, Valor]
        linha = [data, descricao, f'{valor:.2f}'.replace('.', ',')]
        sh.append_row(linha)
        return True
    except Exception as e:
        print(f"Erro ao salvar na planilha: {e}")
        return False

# --- Rota Principal do Webhook ---

@app.route('/webhook', methods=['POST'])
def webhook():
    """Recebe as mensagens do WhatsApp via Twilio."""
    from datetime import datetime
    resposta = MessagingResponse()
    mensagem_recebida = request.values.get('Body', '')
    
    # --- LÓGICA PARA IMAGENS ---
    if 'NumMedia' in request.values and int(request.values['NumMedia']) > 0:
        url_imagem = request.values['MediaUrl0']
        
        texto_extraido = extrair_texto_da_imagem(url_imagem)
        
        if not texto_extraido:
            resposta.message("Não consegui ler o texto da imagem. Tente novamente.")
            return str(resposta)
            
        valor, data = extrair_informacoes_do_texto(texto_extraido)
        
        if valor:
            # Usa a legenda da imagem como descrição
            descricao = mensagem_recebida if mensagem_recebida else "Compra via Imagem"
            data_final = data if data else datetime.now().strftime('%d/%m/%Y')
            salvar_na_planilha(data_final, descricao, valor)
            
            msg_confirmacao = f"✅ Lançamento por imagem registrado!\n\nDescrição: {descricao}\nValor: R$ {valor:.2f}\nData: {data_final}"
            resposta.message(msg_confirmacao)
        else:
            resposta.message("Não encontrei um valor monetário claro na imagem. 😥\n\nTexto lido:\n" + texto_extraido[:200])

    # --- LÓGICA PARA MENSAGENS DE TEXTO ---
    elif mensagem_recebida:
        match_gasto_manual = re.search(r'(.+?)\s+([\d.,]+)\s*$', mensagem_recebida.strip())
        
        if match_gasto_manual:
            descricao_manual = match_gasto_manual.group(1).strip()
            valor_manual_str = match_gasto_manual.group(2).replace(',', '.')
            valor_manual = float(valor_manual_str)
            
            data_hoje = datetime.now().strftime('%d/%m/%Y')
            
            salvar_na_planilha(data_hoje, descricao_manual, valor_manual)
            
            msg_confirmacao = (f"✅ Lançamento manual registrado!\n\nDescrição: {descricao_manual}\nValor: R$ {valor_manual:.2f}\nData: {data_hoje}")
            resposta.message(msg_confirmacao)
        else:
            resposta.message("Não entendi. Para registrar um gasto, envie 'Gasolina 50' ou uma foto com legenda.")

    return str(resposta)

if __name__ == '__main__':
    # Para rodar localmente, o Flask iniciará um servidor na porta 5000
    app.run(port=5000, debug=True)