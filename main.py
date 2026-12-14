import discord
from discord.ext import commands
import os
from keep_alive import keep_alive

# حط التوكن هنا أو في متغيرات الاستضافة باسم DISCORD_TOKEN
TOKEN = os.getenv("DISCORD_TOKEN") or "YOUR_BOT_TOKEN_HERE"

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

class StorePanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    # الصف الأول
    @discord.ui.button(label="لوحة الترحيب", emoji="👋", style=discord.ButtonStyle.primary, custom_id="btn_welcome", row=0)
    async def welcome(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("👋 أهلاً بك! هنا يمكنك إعداد رسالة الترحيب بالأعضاء الجدد.", ephemeral=True)

    @discord.ui.button(label="لوحة القوانين", emoji="📜", style=discord.ButtonStyle.primary, custom_id="btn_rules", row=0)
    async def rules(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("📜 يرجى قراءة قوانين المتجر قبل البدء بالشراء.", ephemeral=True)

    @discord.ui.button(label="لوحة التقييمات", emoji="⭐", style=discord.ButtonStyle.primary, custom_id="btn_reviews", row=0)
    async def reviews(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("⭐ هنا تجد تقييمات العملاء السابقين للمتجر.", ephemeral=True)

    @discord.ui.button(label="لوحة البرودكاست", emoji="📢", style=discord.ButtonStyle.primary, custom_id="btn_broadcast", row=0)
    async def broadcast(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("📢 هذه اللوحة مخصصة للإدارة لإرسال الإعلانات.", ephemeral=True)

    # الصف الثاني
    @discord.ui.button(label="لوحة الاستدعاء", emoji="💠", style=discord.ButtonStyle.primary, custom_id="btn_invite", row=1)
    async def invite(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("💠 يمكنك الحصول على روابط الاستدعاء الخاصة بك من هنا.", ephemeral=True)

    @discord.ui.button(label="لوحة الدعم", emoji="🎧", style=discord.ButtonStyle.primary, custom_id="btn_support", row=1)
    async def support(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🎧 جاري تحويلك إلى فريق الدعم الفني...", ephemeral=True)

    @discord.ui.button(label="لوحة التكت", emoji="🎫", style=discord.ButtonStyle.primary, custom_id="btn_tickets", row=1)
    async def tickets(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🎫 تم إنشاء تذكرة دعم لك، يرجى الانتظار.", ephemeral=True)

    @discord.ui.button(label="لوحة الأوتو", emoji="⚙️", style=discord.ButtonStyle.primary, custom_id="btn_auto", row=1)
    async def auto(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("⚙️ إعدادات الردود التلقائية للمتجر.", ephemeral=True)

    # الصف الثالث
    @discord.ui.button(label="إرسال برودكاست", emoji="📩", style=discord.ButtonStyle.secondary, custom_id="btn_send_bc", row=2)
    async def send_bc(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("📩 يرجى تحديد الرسالة التي تريد إرسالها.", ephemeral=True)

    @discord.ui.button(label="استدعاء شخص أو رتبة", emoji="👥", style=discord.ButtonStyle.secondary, custom_id="btn_ping", row=2)
    async def ping(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("👥 تم إرسال الاستدعاء بنجاح.", ephemeral=True)

    @discord.ui.button(label="لوحة الألعاب", emoji="🎮", style=discord.ButtonStyle.secondary, custom_id="btn_games", row=2)
    async def games(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🎮 ألعاب المتجر والجوائز.", ephemeral=True)

    # الصف الرابع
    @discord.ui.button(label="التقييم", emoji="📝", style=discord.ButtonStyle.secondary, custom_id="btn_rate", row=3)
    async def rate(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("📝 شكراً لتقييمك! يرجى كتابة تقييمك في الشات.", ephemeral=True)

    @discord.ui.button(label="الحضور", emoji="🕒", style=discord.ButtonStyle.secondary, custom_id="btn_attendance", row=3)
    async def attendance(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🕒 تم تسجيل حضورك في المتجر.", ephemeral=True)

    @discord.ui.button(label="الغيف أواي", emoji="🎁", style=discord.ButtonStyle.secondary, custom_id="btn_giveaway", row=3)
    async def giveaway(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🎁 جاري الدخول في السحب على الجوائز...", ephemeral=True)

    @discord.ui.button(label="السجلات", emoji="📋", style=discord.ButtonStyle.secondary, custom_id="btn_logs", row=3)
    async def logs(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("📋 سجلات عمليات المتجر.", ephemeral=True)

    # الصف الخامس
    @discord.ui.button(label="لوحة الشارات", emoji="🏅", style=discord.ButtonStyle.secondary, custom_id="btn_badges", row=4)
    async def badges(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🏅 الشارات المتاحة في المتجر.", ephemeral=True)


@bot.event
async def on_ready():
    print(f"✅ البوت شغال باسم: {bot.user}")

@bot.command(name="setup")
@commands.has_permissions(administrator=True)
async def setup_panel(ctx):
    try:
        await ctx.message.delete()
    except:
        pass

    embed = discord.Embed(
        title="Test Ghost Control Panel",
        description="""🛠️ **System Panel | لوحة تحكم السیستم**
اختر النظام الذي تريد إدارته. ينقح كل زر لوحة أو طلبًا جديدًا. وتبقى اللوحة مكانها.

**لوحات الأنظمة**
الترحيب • القوانین • التقييمات • البرودكاست • الاستدعاء • الدعم • التكت • الألعاب • الأوتو
• التقييم • الحضور • الغیف أواي • السجلات • الشارات

**اختصارات سريعة**
إرسال برودكاست • استدعاء عضو أو رتبة

التحكم مخصص لمن لديه صلاحية **Administrator**.""",
        color=0x2b2d31
    )
    embed.set_thumbnail(url="https://i.ibb.co/yBqfbLP5/32d018c8caf137b4d485db7ca94360ae.webp")
    embed.set_footer(text="Ghost Bot • Ghost System")

    await ctx.send(embed=embed, view=StorePanel())

if __name__ == "__main__":
    keep_alive()
    bot.run(TOKEN)