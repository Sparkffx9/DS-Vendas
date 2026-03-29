from dotenv import load_dotenv
import os

load_dotenv()
import discord
from discord.ext import commands
from datetime import datetime

TOKEN = os.getenv('DISCORD_TOKEN')
PIX_KEY = os.getenv('PIX_KEY')
OWNER_ID = int(os.getenv('OWNER_ID'))  # ID do dono do bot
ALLOWED_USER_IDS = set(
    int(x.strip()) for x in os.getenv('ALLOWED_USER_IDS', '1337497318513053726') .split(',') if x.strip()
)

intents = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=intents)



def is_authorized(user_id: int) -> bool:
    return user_id == OWNER_ID or user_id in ALLOWED_USER_IDS


async def check_authorized(interaction: discord.Interaction):
    if not is_authorized(interaction.user.id):
        await interaction.response.send_message('Apenas usuários autorizados podem executar este comando.', ephemeral=True)
        return False
    return True

options = []  # SEM PRODUTO PADRÃO
products_categories = {}  # Categorias de produtos com opções específicas
carts = {}
tickets = {}
category_messages = {}  # Armazena message_id e channel_id para cada categoria: {category_name: {"msg_id": id, "channel_id": id}}

def parse_hex_color(value: str):
    if not value:
        return None
    v = value.strip().lstrip("#")
    if len(v) not in (6, 8):
        raise ValueError("Formato de cor inválido. Use #RRGGBB ou RRGGBB.")
    return int(v, 16)


def make_store_embed():
    return discord.Embed(
        title=store_settings["embed_title"],
        description=store_settings["embed_description"],
        color=store_settings["embed_color"]
    ).set_author(name=store_settings["server_name"]).set_footer(text=store_settings["footer"])


store_settings = {
    "server_name": "Ds Apostas",
    "embed_title": "Loja da DS Apostas",
    "embed_description": "Produtos por preços acessiveis e confiaveis. Escolha um produto e finalize sua compra no Pix.",
    "embed_color": 0x2ecc71,  # verde
    "cart_title": "Carrinho",
    "cart_description": "Confira os itens selecionados e finalize a compra.",
    "footer": "#DS Apostas"
}

restock_channel_id = None  # ID do canal para mensagens de restock


# =========================
# CARRINHO
# =========================

class CartView(discord.ui.View):
    def __init__(self, user_id):
        super().__init__(timeout=None)
        self.user_id = user_id

    @discord.ui.button(label="Finalizar Compra", style=discord.ButtonStyle.success)
    async def finalizar(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            return await interaction.response.send_message("Só o dono pode finalizar.", ephemeral=True)

        cart = carts.get(self.user_id, [])
        if not cart:
            return await interaction.response.send_message("Carrinho vazio.", ephemeral=True)

        await interaction.response.defer()

        thread = await interaction.channel.create_thread(
            name=f"compra-{interaction.user.name}",
            type=discord.ChannelType.private_thread
        )

        # Garantir que apenas o comprador e o dono tenham acesso ao canal/thread de compra
        try:
            await thread.add_user(interaction.user)
        except Exception:
            pass

        owner_member = interaction.guild.get_member(OWNER_ID)
        if owner_member:
            try:
                await thread.add_user(owner_member)
            except Exception:
                pass

        total = sum(i["price"] * i["qty"] for i in cart)

        # Detectar qual categoria foi usada (se houver)
        category_used = None
        if cart and "category" in cart[0]:
            category_used = cart[0]["category"]

        tickets[thread.id] = {
            "user": interaction.user,
            "cart": cart.copy(),
            "total": total,
            "category": category_used,
            "thread_id": thread.id
        }

        embed = discord.Embed(title="Pagamento via Pix")
        embed.add_field(name="Total", value=f"R$ {total:.2f}")
        embed.add_field(name="Chave Pix", value=PIX_KEY)
        embed.set_footer(text="Após pagar, clique em 'Já paguei'")

        await thread.send(embed=embed, view=PaymentView(thread.id))

        carts[self.user_id] = []

        await interaction.followup.send(f"Ticket criado: {thread.mention}", ephemeral=True)


# =========================
# PAGAMENTO
# =========================

class PaymentView(discord.ui.View):
    def __init__(self, thread_id):
        super().__init__(timeout=None)
        self.thread_id = thread_id

    @discord.ui.button(label="Já paguei", style=discord.ButtonStyle.success)
    async def paid(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = tickets.get(self.thread_id)

        if not ticket:
            return await interaction.response.send_message("Erro no ticket.", ephemeral=True)

        if interaction.user.id != ticket["user"].id and interaction.user.id != OWNER_ID:
            return await interaction.response.send_message("Você não tem permissão para marcar o pagamento desta compra.", ephemeral=True)

        await interaction.response.defer()

        # Apenas informar que o pagamento foi solicitado, aguardar confirmação do dono
        await interaction.followup.send("✅ Pagamento solicitado! Aguardando confirmação do dono.", ephemeral=True)

        # Não entregar ainda, nem fechar canal


# =========================
# PRODUTOS
# =========================

class ProductSelect(discord.ui.Select):
    def __init__(self):
        # Filtra apenas produtos com estoque > 0
        opts = [
            discord.SelectOption(label=p["name"], description=f"R$ {p['price']} | Stock: {p.get('stock', 0)}")
            for p in options if p.get("stock", 0) > 0
        ]
        super().__init__(placeholder="Escolha um produto", options=opts, min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        product = next(p for p in options if p["name"] == self.values[0])

        # Verificar estoque
        if product.get("stock", 0) <= 0:
            return await interaction.followup.send("❌ Este produto está fora de estoque.", ephemeral=True)

        cart = carts.setdefault(interaction.user.id, [])

        found = next((i for i in cart if i["name"] == product["name"]), None)

        # Verificar limite de estoque por item
        stock_restante = product.get("stock", 0)
        quantidade_no_carrinho = sum(i["qty"] for i in cart if i["name"] == product["name"])

        if quantidade_no_carrinho >= stock_restante:
            return await interaction.followup.send(f"❌ Estoque insuficiente! Disponível: {stock_restante}", ephemeral=True)

        if found:
            found["qty"] += 1
        else:
            cart.append({"name": product["name"], "price": product["price"], "qty": 1})

        total = sum(i["price"] * i["qty"] for i in cart)

        embed = discord.Embed(
            title=store_settings.get('cart_title', 'Carrinho'),
            description=store_settings.get('cart_description', ''),
            color=store_settings.get('embed_color', 0x2ecc71)
        )
        
        items_text = ""
        for i in cart:
            product_info = next((p for p in options if p["name"] == i["name"]), {})
            stock_display = f"(Stock: {product_info.get('stock', 0)})"
            items_text += f"{i['qty']}x {i['name']} - R$ {i['price'] * i['qty']:.2f} {stock_display}\n"
        
        embed.add_field(name="Itens", value=items_text if items_text else "Vazio")
        embed.add_field(name="Total", value=f"R$ {total:.2f}", inline=False)

        await interaction.followup.send(embed=embed, view=CartView(interaction.user.id), ephemeral=True)


class StoreView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(ProductSelect())


# =========================
# COMANDOS
# =========================





@bot.tree.command(name="customizar_loja")
async def customizar_loja(
    interaction: discord.Interaction,
    server_name: str = None,
    titulo: str = None,
    descricao: str = None,
    cor: str = None,
    footer: str = None
):
    if not await check_authorized(interaction):
        return
    
    if server_name:
        store_settings['server_name'] = server_name
    if titulo:
        store_settings['embed_title'] = titulo
    if descricao:
        store_settings['embed_description'] = descricao
    if cor:
        try:
            store_settings['embed_color'] = parse_hex_color(cor)
        except ValueError as e:
            return await interaction.response.send_message(str(e), ephemeral=True)
    if footer:
        store_settings['footer'] = footer

    await interaction.response.send_message('Configurações atualizadas com sucesso!', ephemeral=True)


@bot.tree.command(name="setcanalrestock")
async def setcanalrestock(interaction: discord.Interaction, canal: discord.TextChannel):
    """Define o canal para mensagens de restock"""
    if not await check_authorized(interaction):
        return
    
    global restock_channel_id
    restock_channel_id = canal.id
    await interaction.response.send_message(f'Canal de restock definido para {canal.mention}!', ephemeral=True)








@bot.tree.command(name="atualizarstock")
async def atualizarstock(interaction: discord.Interaction, nome: str, quantidade: int):
    if not await check_authorized(interaction):
        return

    product = next((p for p in options if p["name"] == nome), None)
    if not product:
        return await interaction.response.send_message(f"Produto '{nome}' não encontrado.", ephemeral=True)

    old_stock = product.get("stock", 0)
    new_stock = old_stock + quantidade
    if new_stock < 0:
        new_stock = 0

    product["stock"] = new_stock
    await interaction.response.send_message(
        f"Estoque do produto '{nome}' modificado de {old_stock} para {new_stock} (Δ {quantidade}).",
        ephemeral=True
    )

    # Enviar mensagem de restock se quantidade adicionada > 0 e canal definido
    if quantidade > 0 and restock_channel_id:
        channel = bot.get_channel(restock_channel_id)
        if channel:
            embed = discord.Embed(
                title="RESTOCK!",
                color=0x00ff00,  # verde
                timestamp=discord.utils.utcnow()
            )
            embed.add_field(name="Produto", value=nome, inline=False)
            embed.add_field(name="Stock", value=f"{new_stock}x", inline=False)
            embed.add_field(name="Data", value=datetime.now().strftime("%d/%m/%Y %H:%M"), inline=False)
            embed.add_field(name="", value="||@Membros||", inline=False)
            try:
                await channel.send(embed=embed)
            except Exception as e:
                print(f"Erro ao enviar mensagem de restock: {e}")

    # Se um embed de categoria estiver ativo para este produto simples, atualiza o produto comum também
    # (não há categoria, então apenas nada a fazer aqui).




# =========================
# CATEGORIA DE PRODUTOS COM OPÇÕES
# =========================

@bot.tree.command(name="criarcat")
async def criarcat(interaction: discord.Interaction, nome_categoria: str, titulo_embed: str, descricao: str, imagem_url: str = None):
    """Cria uma categoria de produto com múltiplas opções (como Contas Nitradas com Mensal/Trimestral/Anual)"""
    if not await check_authorized(interaction):
        return

    if nome_categoria in products_categories:
        return await interaction.response.send_message(f"Categoria '{nome_categoria}' já existe.", ephemeral=True)

    products_categories[nome_categoria] = {
        "title": titulo_embed,
        "description": descricao,
        "image_url": imagem_url,
        "options": []
    }

    await interaction.response.send_message(f"✅ Categoria '{nome_categoria}' criada com sucesso!", ephemeral=True)


@bot.tree.command(name="adicionaropcao")
async def adicionaropcao(interaction: discord.Interaction, categoria: str, nome_opcao: str, preco: float, stock: int, info_entrega: str):
    """Adiciona uma opção específica dentro de uma categoria"""
    if not await check_authorized(interaction):
        return

    if categoria not in products_categories:
        return await interaction.response.send_message(f"Categoria '{categoria}' não encontrada.", ephemeral=True)

    products_categories[categoria]["options"].append({
        "name": nome_opcao,
        "price": preco,
        "stock": stock,
        "delivery": info_entrega
    })

    await interaction.response.send_message(f"✅ Opção '{nome_opcao}' adicionada à categoria '{categoria}'!", ephemeral=True)


@bot.tree.command(name="atualizaropcaostock")
async def atualizaropcaostock(interaction: discord.Interaction, categoria: str, nome_opcao: str, quantidade: int):
    """Atualiza o estoque de uma opção específica"""
    if not await check_authorized(interaction):
        return

    if categoria not in products_categories:
        return await interaction.response.send_message(f"Categoria '{categoria}' não encontrada.", ephemeral=True)

    option = next((o for o in products_categories[categoria]["options"] if o["name"] == nome_opcao), None)
    if not option:
        return await interaction.response.send_message(f"Opção '{nome_opcao}' não encontrada.", ephemeral=True)

    old_stock = option.get("stock", 0)
    new_stock = old_stock + quantidade
    if new_stock < 0:
        new_stock = 0

    option["stock"] = new_stock
    await interaction.response.send_message(
        f"✅ Stock de '{nome_opcao}' em '{categoria}' modificado de {old_stock} para {new_stock} (Δ {quantidade}).",
        ephemeral=True
    )

    # Enviar mensagem de restock se quantidade adicionada > 0 e canal definido
    if quantidade > 0 and restock_channel_id:
        channel = bot.get_channel(restock_channel_id)
        if channel:
            embed = discord.Embed(
                title="RESTOCK!",
                color=0x00ff00,  # verde
                timestamp=discord.utils.utcnow()
            )
            embed.add_field(name="Produto", value=f"{nome_opcao} ({categoria})", inline=False)
            embed.add_field(name="Stock", value=f"{new_stock}x", inline=False)
            embed.add_field(name="Data", value=datetime.now().strftime("%d/%m/%Y %H:%M"), inline=False)
            embed.add_field(name="", value="||@Membros||", inline=False)
            try:
                await channel.send(embed=embed)
            except Exception as e:
                print(f"Erro ao enviar mensagem de restock: {e}")

    # Atualiza mensagem de categoria caso exista
    cat_info = category_messages.get(categoria)
    if cat_info:
        channel = bot.get_channel(cat_info.get("channel_id"))
        if channel:
            try:
                msg = await channel.fetch_message(cat_info.get("msg_id"))
                # Recria embed com valores atualizados
                cat_data = products_categories[categoria]
                updated_embed = discord.Embed(
                    title=cat_data["title"],
                    description=cat_data["description"],
                    color=store_settings["embed_color"]
                )
                if cat_data.get("image_url"):
                    updated_embed.set_image(url=cat_data["image_url"])

                options_text = ""
                opcoes_disponiveis = 0
                for o in cat_data["options"]:
                    stock_status = "✅ Em Estoque" if o["stock"] > 0 else "❌ Fora de Estoque"
                    options_text += f"▸ **{o['name']}** - R$ {o['price']:.2f} | Stock: {o['stock']} | {stock_status}\n"
                    if o["stock"] > 0:
                        opcoes_disponiveis += 1

                updated_embed.add_field(name="Opções Disponíveis", value=options_text or "Nenhuma opção", inline=False)
                updated_embed.set_footer(text=store_settings.get("footer", ""))

                if opcoes_disponiveis > 0:
                    await msg.edit(embed=updated_embed, view=CategoryView(categoria))
                else:
                    await msg.edit(embed=updated_embed, view=None)
            except Exception as e:
                print(f"Erro ao atualizar embed de categoria após atualizaropcaostock: {e}")


@bot.tree.command(name="listarcat")
async def listarcat(interaction: discord.Interaction):
    """Lista todas as categorias e suas opções"""
    if not await check_authorized(interaction):
        return

    if not products_categories:
        return await interaction.response.send_message("Nenhuma categoria criada.", ephemeral=True)

    text = "**CATEGORIAS CADASTRADAS:**\n\n"
    for cat_name, cat_data in products_categories.items():
        text += f"📦 **{cat_name}** - {len(cat_data['options'])} opções\n"
        for opt in cat_data["options"]:
            stock_status = "✅" if opt["stock"] > 0 else "❌"
            text += f"  • {opt['name']}: R$ {opt['price']:.2f} | Stock: {opt['stock']} {stock_status}\n"
        text += "\n"

    await interaction.response.send_message(text, ephemeral=True)


@bot.tree.command(name="removercategoria")
async def removercategoria(interaction: discord.Interaction, categoria: str):
    """Remove uma categoria completa"""
    if not await check_authorized(interaction):
        return

    if categoria not in products_categories:
        return await interaction.response.send_message(f"Categoria '{categoria}' não encontrada.", ephemeral=True)

    del products_categories[categoria]
    await interaction.response.send_message(f"✅ Categoria '{categoria}' removida!", ephemeral=True)


class CategoryOptionSelect(discord.ui.Select):
    def __init__(self, categoria):
        self.categoria = categoria
        cat_data = products_categories[categoria]
        opts = [
            discord.SelectOption(
                label=f"{o['name']} - R$ {o['price']:.2f}",
                value=o["name"],
                description=f"Stock: {o['stock']}" if o["stock"] > 0 else "Fora de estoque"
            )
            for o in cat_data["options"] if o["stock"] > 0
        ]
        super().__init__(placeholder="Escolha uma opção", options=opts, min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        cat_data = products_categories[self.categoria]
        option = next(o for o in cat_data["options"] if o["name"] == self.values[0])

        if option["stock"] <= 0:
            return await interaction.followup.send("❌ Esta opção está fora de estoque.", ephemeral=True)

        cart = carts.setdefault(interaction.user.id, [])
        cart_key = f"{self.categoria}|{option['name']}"

        found = next((i for i in cart if i["cart_key"] == cart_key), None)

        quantidade_no_carrinho = sum(i["qty"] for i in cart if i["cart_key"] == cart_key)

        if quantidade_no_carrinho >= option["stock"]:
            return await interaction.followup.send(f"❌ Estoque insuficiente! Disponível: {option['stock']}", ephemeral=True)

        if found:
            found["qty"] += 1
        else:
            cart.append({
                "cart_key": cart_key,
                "category": self.categoria,
                "name": option["name"],
                "price": option["price"],
                "qty": 1,
                "delivery": option["delivery"]
            })

        total = sum(i["price"] * i["qty"] for i in cart)

        embed = discord.Embed(
            title=store_settings.get('cart_title', 'Carrinho'),
            description=store_settings.get('cart_description', ''),
            color=store_settings.get('embed_color', 0x2ecc71)
        )

        items_text = ""
        for i in cart:
            items_text += f"• {i['qty']}x {i['name']} - R$ {i['price'] * i['qty']:.2f}\n"

        embed.add_field(name="Itens", value=items_text if items_text else "Vazio")
        embed.add_field(name="Total", value=f"R$ {total:.2f}", inline=False)

        await interaction.followup.send(embed=embed, view=CartView(interaction.user.id), ephemeral=True)


class CategoryView(discord.ui.View):
    def __init__(self, categoria):
        super().__init__(timeout=None)
        self.add_item(CategoryOptionSelect(categoria))


@bot.tree.command(name="mostrarcategoria")
async def mostrarcategoria(interaction: discord.Interaction, categoria: str):
    """Mostra uma categoria com todas as suas opções"""
    await interaction.response.defer()
    
    if categoria not in products_categories:
        return await interaction.followup.send(f"Categoria '{categoria}' não encontrada.", ephemeral=True)

    cat_data = products_categories[categoria]

    embed = discord.Embed(
        title=cat_data["title"],
        description=cat_data["description"],
        color=store_settings["embed_color"]
    )

    if cat_data["image_url"]:
        embed.set_image(url=cat_data["image_url"])

    options_text = ""
    opcoes_disponiveis = 0
    for o in cat_data["options"]:
        stock_status = "✅ Em Estoque" if o["stock"] > 0 else "❌ Fora de Estoque"
        options_text += f"▸ **{o['name']}** - R$ {o['price']:.2f} | Stock: {o['stock']} | {stock_status}\n"
        if o["stock"] > 0:
            opcoes_disponiveis += 1

    embed.add_field(name="Opções Disponíveis", value=options_text if options_text else "Nenhuma opção", inline=False)
    embed.set_footer(text=store_settings["footer"])

    # Só enviar com botão se houver opções disponíveis
    if opcoes_disponiveis > 0:
        msg = await interaction.followup.send(embed=embed, view=CategoryView(categoria))
        # Guardar o ID da mensagem e canal
        category_messages[categoria] = {"msg_id": msg.id, "channel_id": interaction.channel_id}
    else:
        await interaction.followup.send(embed=embed)


@bot.tree.command(name="confirmarpagamento")
async def confirmarpagamento(interaction: discord.Interaction, thread_id: str):
    await interaction.response.defer()
    
    try:
        thread_id_int = int(thread_id)
    except ValueError:
        return await interaction.followup.send("ID do thread inválido.", ephemeral=True)

    ticket = tickets.get(thread_id_int)

    if not ticket:
        return await interaction.followup.send("Ticket não encontrado.", ephemeral=True)

    # Verificar se o usuário é o dono do bot
    if interaction.user.id != OWNER_ID:
        return await interaction.followup.send("Apenas o dono do bot pode confirmar pagamentos.", ephemeral=True)

    user = ticket["user"]

    # DESCONTAR DO ESTOQUE (Suporta tanto produtos simples quanto opções de categorias)
    for item in ticket["cart"]:
        # Se é produto de categoria
        if "category" in item:
            cat_data = products_categories.get(item["category"])
            if cat_data:
                option = next((o for o in cat_data["options"] if o["name"] == item["name"]), None)
                if option:
                    option["stock"] = max(0, option.get("stock", 0) - item["qty"])
                    print(f"✅ Stock decrementado: {item['name']} = {option['stock']}")
                else:
                    print(f"❌ Opção não encontrada: {item['name']} na categoria {item['category']}")
            else:
                print(f"❌ Categoria não encontrada: {item['category']}")
        # Se é produto simples
        else:
            product = next((p for p in options if p["name"] == item["name"]), None)
            if product:
                product["stock"] = max(0, product.get("stock", 0) - item["qty"])
                print(f"✅ Stock decrementado: {item['name']} = {product['stock']}")
            else:
                print(f"❌ Produto não encontrado: {item['name']}")

    # EDITAR EMBED DA CATEGORIA COM ESTOQUE ATUALIZADO
    if ticket.get("category"):
        try:
            categoria = ticket["category"]
            cat_info = category_messages.get(categoria)
            
            if cat_info:
                msg_id = cat_info["msg_id"]
                channel_id = cat_info["channel_id"]
                channel = bot.get_channel(channel_id)
                
                if channel:
                    cat_data = products_categories.get(categoria)
                    if cat_data:
                        # Recriar embed com estoque atualizado
                        updated_embed = discord.Embed(
                            title=cat_data["title"],
                            description=cat_data["description"],
                            color=store_settings["embed_color"]
                        )

                        if cat_data["image_url"]:
                            updated_embed.set_image(url=cat_data["image_url"])

                        options_text = ""
                        opcoes_disponiveis = 0
                        for o in cat_data["options"]:
                            stock_status = "✅ Em Estoque" if o["stock"] > 0 else "❌ Fora de Estoque"
                            options_text += f"▸ **{o['name']}** - R$ {o['price']:.2f} | Stock: {o['stock']} | {stock_status}\n"
                            if o["stock"] > 0:
                                opcoes_disponiveis += 1

                        updated_embed.add_field(name="Opções Disponíveis", value=options_text if options_text else "Nenhuma opção", inline=False)
                        updated_embed.set_footer(text=store_settings["footer"])

                        # Buscar a mensagem e editar
                        try:
                            msg = await channel.fetch_message(msg_id)
                            if opcoes_disponiveis > 0:
                                await msg.edit(embed=updated_embed, view=CategoryView(categoria))
                            else:
                                await msg.edit(embed=updated_embed, view=None)
                            print(f"✅ Embed da categoria '{categoria}' atualizada no canal!")
                        except discord.NotFound:
                            print(f"❌ Mensagem da categoria não encontrada (ID: {msg_id}).")
                        except Exception as e:
                            print(f"❌ Erro ao editar embed da categoria: {e}")
        except Exception as e:
            print(f"❌ Erro ao atualizar categoria: {e}")

    delivery = ""

    for item in ticket["cart"]:
        # Se é produto de categoria
        if "category" in item:
            delivery += f"**{item['name']}** (Qtd: {item['qty']})\n{item.get('delivery', 'Sem info')}\n\n"
        # Se é produto simples
        else:
            product = next((p for p in options if p["name"] == item["name"]), None)
            if product:
                delivery += f"{product['delivery']}\n{product.get('info', '')}\n\n"

    # CRIAR EMBED DE COMPRA REALIZADA
    embed = discord.Embed(
        title="✅ Entrega Realizada!",
        color=0x2ecc71,
        timestamp=discord.utils.utcnow()
    )
    
    # Adicionar username do usuário
    embed.set_author(name=user.name, icon_url=user.avatar.url if user.avatar else None)
    
    # Adicionar itens do carrinho
    items_text = ""
    for item in ticket["cart"]:
        items_text += f"• {item['qty']}x {item['name']} - R$ {item['price'] * item['qty']:.2f}\n"
    
    embed.add_field(name="🛒 Carrinho", value=items_text if items_text else "Vazio", inline=False)
    
    # Adicionar valor total
    embed.add_field(name="💰 Valor pago", value=f"R$ {ticket['total']:.2f}", inline=False)
    
    # Adicionar informações de entrega
    if delivery:
        embed.add_field(name="📦 Informações de Entrega", value=delivery, inline=False)
    
    embed.set_footer(text="DS Vendas #100 • Hoje às {}".format(discord.utils.utcnow().strftime("%H:%M")))

    # ENTREGA AUTOMÁTICA - Enviar via DM
    try:
        await user.send(embed=embed)
    except discord.NotFound as e:
        print("Erro ao enviar DM ao usuário (canal privado fechado, usuário bloqueou o bot, etc.):", e)

    await interaction.followup.send("✅ Pagamento confirmado e pedido enviado por DM.", ephemeral=True)

    # REFRESH - Reenviar embed com estoque atualizado para o thread
    if ticket.get("category"):
        try:
            channel = interaction.guild.get_thread(thread_id_int)
            if channel:
                cat_data = products_categories.get(ticket["category"])
                if cat_data:
                    # Recriar embed com estoque atualizado
                    refresh_embed = discord.Embed(
                        title=cat_data["title"],
                        description="📊 **ESTOQUE ATUALIZADO** (Stock após sua compra)",
                        color=0xFFD700  # Amarelo para destacar que é refresh
                    )

                    if cat_data["image_url"]:
                        refresh_embed.set_image(url=cat_data["image_url"])

                    options_text = ""
                    opcoes_disponiveis = 0
                    for o in cat_data["options"]:
                        stock_status = "✅ Em Estoque" if o["stock"] > 0 else "❌ Fora de Estoque"
                        options_text += f"▸ **{o['name']}** - R$ {o['price']:.2f} | Stock: {o['stock']} | {stock_status}\n"
                        if o["stock"] > 0:
                            opcoes_disponiveis += 1

                    refresh_embed.add_field(name="Opções Disponíveis", value=options_text if options_text else "Nenhuma opção", inline=False)
                    refresh_embed.set_footer(text="Estoque atualizado após confirmação de pagamento")

                    # Só enviar com botão se houver opções disponíveis
                    if opcoes_disponiveis > 0:
                        await channel.send(embed=refresh_embed, view=CategoryView(ticket["category"]))
                    else:
                        await channel.send(embed=refresh_embed)
        except Exception as e:
            print("Erro ao atualizar embed de categoria:", e)

    # Excluir o canal/thread de pedido depois de finalizado
    try:
        channel = interaction.guild.get_thread(thread_id_int)
        if channel:
            await channel.delete(reason="Pedido concluído e canal removido")
    except Exception as e:
        print("Erro ao excluir thread de pedido:", e)

    tickets.pop(thread_id_int, None)


# =========================

@bot.event
async def on_ready():
    await bot.tree.sync()
    print("Bot online!")

bot.run(TOKEN)