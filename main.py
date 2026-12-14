import discord
from discord.ext import commands
import os
from keep_alive import keep_alive

TOKEN = os.getenv("DISCORD_TOKEN") or "YOUR_BOT_TOKEN_HERE"

intents = discord.Intents.default()
intents.message_content = True
intents.guilds = True
intents.members = True

bot = commands.Bot(command_prefix="!", intents=intents)

# ============ إعدادات اللوحة ============
THUMB_URL = "https://i.ibb.co/yBqfbLP5/32d018c8caf137b4d485db7ca94360ae.webp"
BRAND = "KenzStore"
FOOTER = "KenzBot • KenzStore System"


# ============ أدوات مساعدة ============
async def safe_reply(interaction, **kwargs):
    if interaction.response.is_done():
        await interaction.followup.send(ephemeral=True, **kwargs)
    else:
        await interaction.response.send_message(ephemeral=True, **kwargs)


# ============ نوافذ الإدخال (Modals) ============
class CreateChannelModal(discord.ui.Modal, title="إنشاء قناة"):
    name = discord.ui.TextInput(label="اسم القناة", placeholder="example: general", max_length=100)
    ctype = discord.ui.TextInput(
        label="النوع: text / voice / category",
        placeholder="text",
        default="text",
        max_length=10
    )
    private = discord.ui.TextInput(
        label="خاصة؟ اكتب yes أو no",
        placeholder="no",
        default="no",
        max_length=3
    )

    async def on_submit(self, interaction):
        try:
            guild = interaction.guild
            t = self.ctype.value.strip().lower()
            priv = self.private.value.strip().lower() == "yes"
            overwrites = {}
            if priv:
                overwrites = {
                    guild.default_role: discord.PermissionOverwrite(view_channel=False),
                    guild.me: discord.PermissionOverwrite(view_channel=True, manage_channels=True)
                }

            if t == "voice":
                ch = await guild.create_voice_channel(name=self.name.value, overwrites=overwrites)
            elif t == "category":
                ch = await guild.create_category(name=self.name.value)
            else:
                ch = await guild.create_text_channel(name=self.name.value, overwrites=overwrites)

            await interaction.response.send_message(f"✅ تم إنشاء: {ch.mention}", ephemeral=True)
        except discord.Forbidden:
            await interaction.response.send_message("❌ البوت لا يملك صلاحية إدارة القنوات.", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"❌ خطأ: {e}", ephemeral=True)


class CreateRoleModal(discord.ui.Modal, title="إنشاء رتبة"):
    name = discord.ui.TextInput(label="اسم الرتبة", placeholder="VIP", max_length=100)
    color = discord.ui.TextInput(label="اللون HEX بدون #", placeholder="ff0000", default="ffffff", max_length=6)

    async def on_submit(self, interaction):
        try:
            try:
                col = discord.Color(int(self.color.value.strip().replace("#", ""), 16))
            except ValueError:
                col = discord.Color.default()
            role = await interaction.guild.create_role(name=self.name.value, color=col)
            await interaction.response.send_message(f"✅ تم إنشاء الرتبة: {role.mention}", ephemeral=True)
        except discord.Forbidden:
            await interaction.response.send_message("❌ البوت لا يملك صلاحية إدارة الرتب.", ephemeral=True)


class CreateCategoryModal(discord.ui.Modal, title="إنشاء قسم"):
    name = discord.ui.TextInput(label="اسم القسم", placeholder="General", max_length=100)

    async def on_submit(self, interaction):
        try:
            cat = await interaction.guild.create_category(name=self.name.value)
            await interaction.response.send_message(f"✅ تم إنشاء القسم: **{cat.name}**", ephemeral=True)
        except discord.Forbidden:
            await interaction.response.send_message("❌ لا يوجد صلاحية.", ephemeral=True)


class SendEmbedModal(discord.ui.Modal, title="إرسال رسالة / إعلان"):
    title_txt = discord.ui.TextInput(label="العنوان", placeholder="عنوان الرسالة", max_length=256)
    body = discord.ui.TextInput(label="المحتوى", style=discord.TextStyle.paragraph, placeholder="نص الرسالة...", max_length=2000)
    color_hex = discord.ui.TextInput(label="لون الرسالة HEX", default="2b2d31", max_length=6)

    async def on_submit(self, interaction):
        try:
            col = discord.Color(int(self.color_hex.value.strip().replace("#", ""), 16))
        except ValueError:
            col = discord.Color(0x2b2d31)
        embed = discord.Embed(title=self.title_txt.value, description=self.body.value, color=col)
        embed.set_footer(text=FOOTER)
        await interaction.response.send_message(
            "اختر القناة اللي تبغا ترسل فيها الرسالة:",
            view=ChannelPicker(embed),
            ephemeral=True
        )


class RenameServerModal(discord.ui.Modal, title="تغيير اسم السيرفر"):
    new_name = discord.ui.TextInput(label="الاسم الجديد", max_length=100)

    async def on_submit(self, interaction):
        try:
            await interaction.guild.edit(name=self.new_name.value)
            await interaction.response.send_message(f"✅ تم تغيير الاسم إلى: **{self.new_name.value}**", ephemeral=True)
        except discord.Forbidden:
            await interaction.response.send_message("❌ البوت لا يملك صلاحية تعديل السيرفر.", ephemeral=True)


class GiveRoleModal(discord.ui.Modal, title="إعطاء رتبة لعضو"):
    user_id = discord.ui.TextInput(label="ID العضو", placeholder="123456789012345678", max_length=25)
    role_name = discord.ui.TextInput(label="اسم الرتبة", placeholder="VIP", max_length=100)

    async def on_submit(self, interaction):
        try:
            member = interaction.guild.get_member(int(self.user_id.value.strip()))
            role = discord.utils.get(interaction.guild.roles, name=self.role_name.value.strip())
            if not member:
                return await interaction.response.send_message("❌ العضو غير موجود في السيرفر.", ephemeral=True)
            if not role:
                return await interaction.response.send_message("❌ الرتبة غير موجودة.", ephemeral=True)
            await member.add_roles(role)
            await interaction.response.send_message(f"✅ تم إعطاء {role.mention} للعضو {member.mention}", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"❌ خطأ: {e}", ephemeral=True)


class RemoveRoleModal(discord.ui.Modal, title="سحب رتبة من عضو"):
    user_id = discord.ui.TextInput(label="ID العضو", max_length=25)
    role_name = discord.ui.TextInput(label="اسم الرتبة", max_length=100)

    async def on_submit(self, interaction):
        try:
            member = interaction.guild.get_member(int(self.user_id.value.strip()))
            role = discord.utils.get(interaction.guild.roles, name=self.role_name.value.strip())
            if not member or not role:
                return await interaction.response.send_message("❌ العضو أو الرتبة غير موجودة.", ephemeral=True)
            await member.remove_roles(role)
            await interaction.response.send_message(f"✅ تم سحب {role.mention} من {member.mention}", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"❌ خطأ: {e}", ephemeral=True)


# ============ قوائم الاختيار (Selects) ============
class ChannelPicker(discord.ui.View):
    def __init__(self, embed):
        super().__init__(timeout=120)
        self.embed = embed

    @discord.ui.select(cls=discord.ui.ChannelSelect, channel_types=[discord.ChannelType.text], placeholder="اختر القناة...")
    async def pick(self, interaction, select):
        ch = interaction.guild.get_channel(select.values[0].id)
        if ch:
            await ch.send(embed=self.embed)
            await interaction.response.edit_message(content=f"✅ أُرسلت إلى {ch.mention}", embed=None, view=None)
        else:
            await interaction.response.edit_message(content="❌ القناة غير موجودة", embed=None, view=None)


class RolePingPicker(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=120)

    @discord.ui.select(cls=discord.ui.RoleSelect, placeholder="اختر الرتبة للاستدعاء...")
    async def pick_role(self, interaction, select):
        role = interaction.guild.get_role(select.values[0].id)
        await interaction.response.edit_message(content=f"تم إرسال الاستدعاء: {role.mention}", view=None)


class ChannelLockView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=120)

    @discord.ui.select(cls=discord.ui.ChannelSelect, channel_types=[discord.ChannelType.text], placeholder="اختر القناة للقفل/الفتح...")
    async def pick(self, interaction, select):
        ch = interaction.guild.get_channel(select.values[0].id)
        overwrite = ch.overwrites_for(interaction.guild.default_role)
        overwrite.send_messages = False if overwrite.send_messages is not False else True
        try:
            await ch.set_permissions(interaction.guild.default_role, overwrite=overwrite)
            state = "🔒 مقفولة" if overwrite.send_messages is False else "🔓 مفتوحة"
            await interaction.response.edit_message(content=f"{state}: {ch.mention}", view=None)
        except discord.Forbidden:
            await interaction.response.send_message("❌ لا يوجد صلاحية.", ephemeral=True)


# ============ زر التكت ============
class TicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="فتح تذكرة", emoji="🎫", style=discord.ButtonStyle.green, custom_id="ticket_open")
    async def open_ticket(self, interaction, button):
        guild = interaction.guild
        user = interaction.user
        existing = discord.utils.get(guild.channels, name=f"ticket-{user.name.lower()}")
        if existing:
            return await interaction.response.send_message(f"لديك تذكرة مفتوحة: {existing.mention}", ephemeral=True)

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True)
        }
        ch = await guild.create_text_channel(name=f"ticket-{user.name.lower()}", overwrites=overwrites)
        await ch.send(f"مرحباً {user.mention}، اكتب مشكلتك وسيتم الرد عليك.")
        await interaction.response.send_message(f"✅ تم فتح تذكرتك: {ch.mention}", ephemeral=True)


# ============ اللوحة الرئيسية ============
class StorePanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    # الصف 0
    @discord.ui.button(label="إنشاء قناة", emoji="📁", style=discord.ButtonStyle.primary, custom_id="p_channel", row=0)
    async def channel_btn(self, interaction, button):
        await interaction.response.send_modal(CreateChannelModal())

    @discord.ui.button(label="إنشاء رتبة", emoji="🎭", style=discord.ButtonStyle.primary, custom_id="p_role", row=0)
    async def role_btn(self, interaction, button):
        await interaction.response.send_modal(CreateRoleModal())

    @discord.ui.button(label="إنشاء قسم", emoji="🗂️", style=discord.ButtonStyle.primary, custom_id="p_category", row=0)
    async def cat_btn(self, interaction, button):
        await interaction.response.send_modal(CreateCategoryModal())

    @discord.ui.button(label="إرسال إعلان", emoji="📢", style=discord.ButtonStyle.primary, custom_id="p_announce", row=0)
    async def announce_btn(self, interaction, button):
        await interaction.response.send_modal(SendEmbedModal())

    # الصف 1
    @discord.ui.button(label="قوانين السيرفر", emoji="📜", style=discord.ButtonStyle.secondary, custom_id="p_rules", row=1)
    async def rules_btn(self, interaction, button):
        embed = discord.Embed(
            title="📜 قوانين السيرفر",
            description="1. احترام الجميع\n2. ممنوع السبام\n3. ممنوع الإعلانات\n4. اتبع تعليمات الإدارة",
            color=0x2b2d31
        )
        embed.set_footer(text=FOOTER)
        await interaction.response.send_message("اختر القناة لإرسال القوانين:", view=ChannelPicker(embed), ephemeral=True)

    @discord.ui.button(label="لوحة الترحيب", emoji="👋", style=discord.ButtonStyle.secondary, custom_id="p_welcome", row=1)
    async def welcome_btn(self, interaction, button):
        embed = discord.Embed(
            title="👋 أهلاً بك في KenzStore",
            description="نتمنى لك وقتاً ممتعاً معنا. اقرأ القوانين قبل أي شيء.",
            color=0x2b2d31
        )
        embed.set_footer(text=FOOTER)
        await interaction.response.send_message("اختر القناة لإرسال الترحيب:", view=ChannelPicker(embed), ephemeral=True)

    @discord.ui.button(label="لوحة التقييمات", emoji="⭐", style=discord.ButtonStyle.secondary, custom_id="p_reviews", row=1)
    async def reviews_btn(self, interaction, button):
        embed = discord.Embed(
            title="⭐ تقييمات العملاء",
            description="شاركنا تجربتك في المتجر!",
            color=0x2b2d31
        )
        embed.set_footer(text=FOOTER)
        await interaction.response.send_message("اختر القناة لإرسال التقييم:", view=ChannelPicker(embed), ephemeral=True)

    @discord.ui.button(label="فتح تذكرة", emoji="🎫", style=discord.ButtonStyle.success, custom_id="p_ticket", row=1)
    async def ticket_btn(self, interaction, button):
        await interaction.response.send_message("اضغط على الزر لفتح تذكرتك:", view=TicketView(), ephemeral=True)

    # الصف 2
    @discord.ui.button(label="استدعاء رتبة", emoji="👥", style=discord.ButtonStyle.secondary, custom_id="p_ping", row=2)
    async def ping_btn(self, interaction, button):
        await interaction.response.send_message("اختر الرتبة:", view=RolePingPicker(), ephemeral=True)

    @discord.ui.button(label="قفل / فتح قناة", emoji="🔒", style=discord.ButtonStyle.secondary, custom_id="p_lock", row=2)
    async def lock_btn(self, interaction, button):
        await interaction.response.send_message("اختر القناة:", view=ChannelLockView(), ephemeral=True)

    @discord.ui.button(label="إعطاء رتبة", emoji="✅", style=discord.ButtonStyle.secondary, custom_id="p_giverole", row=2)
    async def giverole_btn(self, interaction, button):
        await interaction.response.send_modal(GiveRoleModal())

    @discord.ui.button(label="سحب رتبة", emoji="❌", style=discord.ButtonStyle.secondary, custom_id="p_removerole", row=2)
    async def removerole_btn(self, interaction, button):
        await interaction.response.send_modal(RemoveRoleModal())

    # الصف 3
    @discord.ui.button(label="تغيير اسم السيرفر", emoji="✏️", style=discord.ButtonStyle.secondary, custom_id="p_rename", row=3)
    async def rename_btn(self, interaction, button):
        await interaction.response.send_modal(RenameServerModal())

    @discord.ui.button(label="معلومات السيرفر", emoji="ℹ️", style=discord.ButtonStyle.secondary, custom_id="p_info", row=3)
    async def info_btn(self, interaction, button):
        g = interaction.guild
        embed = discord.Embed(title=f"ℹ️ {g.name}", color=0x2b2d31)
        embed.add_field(name="الأعضاء", value=str(g.member_count), inline=True)
        embed.add_field(name="القنوات", value=str(len(g.channels)), inline=True)
        embed.add_field(name="الرتب", value=str(len(g.roles)), inline=True)
        embed.set_footer(text=FOOTER)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="حذف قناة", emoji="🗑️", style=discord.ButtonStyle.danger, custom_id="p_delchan", row=3)
    async def delchan_btn(self, interaction, button):
        await interaction.response.send_message("اختر القناة المراد حذفها:", view=ChannelDeleteView(), ephemeral=True)


class ChannelDeleteView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=120)

    @discord.ui.select(cls=discord.ui.ChannelSelect, placeholder="اختر القناة للحذف...")
    async def pick(self, interaction, select):
        ch = interaction.guild.get_channel(select.values[0].id)
        if ch:
            try:
                await ch.delete()
                await interaction.response.edit_message(content=f"🗑️ تم حذف القناة.", view=None)
            except discord.Forbidden:
                await interaction.response.send_message("❌ لا يوجد صلاحية.", ephemeral=True)


# ============ أمر إظهار اللوحة ============
@bot.event
async def on_ready():
    bot.add_view(StorePanel())  # الحفاظ على الأزرار بعد إعادة التشغيل
    bot.add_view(TicketView())
    print(f"✅ KenzBot شغال باسم: {bot.user}")


@bot.command(name="setup")
@commands.has_permissions(administrator=True)
async def setup_panel(ctx):
    try:
        await ctx.message.delete()
    except:
        pass

    embed = discord.Embed(
        title=f"{BRAND} Control Panel",
        description=(
            "🛠️ **لوحة تحكم السيرفر**\n"
            "اضغط على أي زر لتنفيذ الإجراء مباشرةً: إنشاء قنوات، رتب، إعلانات، تكتات، وغيرها.\n\n"
            "التحكم مخصص لمن لديه صلاحية **Administrator**."
        ),
        color=0x2b2d31
    )
    embed.set_thumbnail(url=THUMB_URL)
    embed.set_footer(text=FOOTER)
    await ctx.send(embed=embed, view=StorePanel())


if __name__ == "__main__":
    keep_alive()
    bot.run(TOKEN)
