import asyncio
import logging
from datetime import datetime
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, LabeledPrice, PreCheckoutQuery
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
import aiosqlite
import os
from dotenv import load_dotenv

load_dotenv()

# ================== CẤU HÌNH ==================
TOKEN = os.getenv("BOT_TOKEN")
PAYMENT_PROVIDER_TOKEN = os.getenv("PAYMENT_TOKEN", "TEST")

bot = Bot(token=TOKEN, parse_mode="HTML")
dp = Dispatcher(storage=MemoryStorage())

# THAY ID ADMIN CỦA BẠN VÀO ĐÂY (dùng lệnh /id để lấy)
ADMIN_IDS = [123456789]   # ←←← BẮT BUỘC PHẢI THAY

# ================== DATABASE ==================
async def init_db():
    async with aiosqlite.connect("shop.db") as db:
        await db.executescript('''
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY,
                name TEXT,
                price INTEGER,
                description TEXT,
                image TEXT
            );
            CREATE TABLE IF NOT EXISTS cart (
                user_id INTEGER,
                product_id INTEGER,
                quantity INTEGER DEFAULT 1,
                PRIMARY KEY (user_id, product_id)
            );
            CREATE TABLE IF NOT EXISTS orders (
                order_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                total_amount INTEGER,
                status TEXT DEFAULT 'pending',
                created_at TEXT,
                payment_method TEXT
            );
            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER,
                product_id INTEGER,
                quantity INTEGER,
                price INTEGER
            );
        ''')
        await db.commit()

        # Thêm sản phẩm mẫu nếu chưa có
        async with db.execute("SELECT COUNT(*) FROM products") as cursor:
            if (await cursor.fetchone())[0] == 0:
                products = [
                    (1, "iPhone 16 Pro", 32990000, "256GB - Desert Titanium", None),
                    (2, "MacBook Air M3", 28990000, "13 inch - 16GB RAM", None),
                    (3, "AirPods Pro 2", 5990000, "Chống ồn chủ động", None),
                    (4, "Apple Watch Ultra 2", 18990000, "Titanium Case", None),
                ]
                await db.executemany("INSERT OR REPLACE INTO products VALUES(?, ?, ?, ?, ?)", products)
                await db.commit()

# ================== STATES ==================
class AdminStates(StatesGroup):
    waiting_for_product_name = State()
    waiting_for_product_price = State()
    waiting_for_product_desc = State()

# ================== KEYBOARDS ==================
def main_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🛍 Danh mục sản phẩm", callback_data="catalog")],
        [InlineKeyboardButton(text="🛒 Giỏ hàng", callback_data="cart")],
        [InlineKeyboardButton(text="📦 Đơn hàng của tôi", callback_data="my_orders")],
    ])

def admin_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📋 Tất cả đơn hàng", callback_data="admin_orders")],
        [InlineKeyboardButton(text="➕ Thêm sản phẩm", callback_data="admin_add_product")],
        [InlineKeyboardButton(text="🔙 Menu chính", callback_data="main")],
    ])

# ================== START ==================
@dp.message(Command("start"))
async def start(message: Message):
    if message.from_user.id in ADMIN_IDS:
        await message.answer("👑 <b>Admin Panel</b>", reply_markup=admin_menu())
    else:
        await message.answer("👋 <b>Chào mừng đến với cửa hàng!</b>", reply_markup=main_menu())

@dp.message(Command("id"))
async def get_id(message: Message):
    await message.answer(f"🆔 ID của bạn: <code>{message.from_user.id}</code>")

# ================== CATALOG ==================
@dp.callback_query(F.data == "catalog")
async def show_catalog(callback: CallbackQuery):
    async with aiosqlite.connect("shop.db") as db:
        async with db.execute("SELECT id, name, price FROM products") as cursor:
            products = await cursor.fetchall()
    
    kb = [[InlineKeyboardButton(text=f"{p[1]} - {p[2]:,}đ", callback_data=f"prod_{p[0]}")] for p in products]
    kb.append([InlineKeyboardButton(text="🔙 Menu chính", callback_data="main")])
    
    await callback.message.edit_text("🛍 <b>Danh mục sản phẩm</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))
    await callback.answer()

@dp.callback_query(F.data.startswith("prod_"))
async def show_product(callback: CallbackQuery):
    product_id = int(callback.data.split("_")[1])
    async with aiosqlite.connect("shop.db") as db:
        async with db.execute("SELECT * FROM products WHERE id = ?", (product_id,)) as cursor:
            product = await cursor.fetchone()
    
    if not product:
        return await callback.answer("Không tìm thấy sản phẩm!", show_alert=True)
    
    text = f"""
<b>{product[1]}</b>
Giá: <b>{product[2]:,} VNĐ</b>
Mô tả: {product[3] or "Đang cập nhật"}
    """
    kb = [
        [InlineKeyboardButton(text="➕ Thêm vào giỏ hàng", callback_data=f"add_{product[0]}")],
        [InlineKeyboardButton(text="🔙 Danh mục", callback_data="catalog")]
    ]
    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))

# ================== CART ==================
@dp.callback_query(F.data.startswith("add_"))
async def add_to_cart(callback: CallbackQuery):
    product_id = int(callback.data.split("_")[1])
    user_id = callback.from_user.id
    async with aiosqlite.connect("shop.db") as db:
        await db.execute(
            "INSERT INTO cart (user_id, product_id, quantity) VALUES (?, ?, 1) "
            "ON CONFLICT(user_id, product_id) DO UPDATE SET quantity = quantity + 1",
            (user_id, product_id)
        )
        await db.commit()
    await callback.answer("✅ Đã thêm vào giỏ hàng!", show_alert=True)

@dp.callback_query(F.data == "cart")
async def show_cart(callback: CallbackQuery):
    user_id = callback.from_user.id
    async with aiosqlite.connect("shop.db") as db:
        async with db.execute("""
            SELECT p.id, p.name, p.price, c.quantity 
            FROM cart c JOIN products p ON c.product_id = p.id 
            WHERE c.user_id = ?
        """, (user_id,)) as cursor:
            items = await cursor.fetchall()
    
    if not items:
        return await callback.message.edit_text("🛒 Giỏ hàng trống!", reply_markup=main_menu())
    
    total = sum(item[2] * item[3] for item in items)
    text = "🛒 <b>Giỏ hàng của bạn</b>\n\n"
    for item in items:
        text += f"• {item[1]} ×{item[3]} = <b>{item[2]*item[3]:,}đ</b>\n"
    text += f"\n<b>Tổng tiền: {total:,} VNĐ</b>"
    
    kb = [
        [InlineKeyboardButton(text="💳 Thanh toán ngay", callback_data="checkout")],
        [InlineKeyboardButton(text="🔙 Menu", callback_data="main")]
    ]
    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))

# ================== PAYMENT ==================
@dp.callback_query(F.data == "checkout")
async def checkout(callback: CallbackQuery):
    user_id = callback.from_user.id
    async with aiosqlite.connect("shop.db") as db:
        async with db.execute("""
            SELECT p.name, p.price, c.quantity 
            FROM cart c JOIN products p ON c.product_id = p.id 
            WHERE c.user_id = ?
        """, (user_id,)) as cursor:
            items = await cursor.fetchall()
    
    if not items:
        return await callback.answer("Giỏ hàng trống!")
    
    prices = [LabeledPrice(label=item[0][:32], amount=item[1] * item[2]) for item in items]
    
    await bot.send_invoice(
        chat_id=callback.message.chat.id,
        title="Đơn hàng từ Cửa Hàng",
        description="Cảm ơn bạn đã mua hàng!",
        payload=f"order_{user_id}_{int(datetime.now().timestamp())}",
        provider_token=PAYMENT_PROVIDER_TOKEN,
        currency="VND",
        prices=prices,
    )

@dp.pre_checkout_query()
async def pre_checkout(pre_checkout_query: PreCheckoutQuery):
    await bot.answer_pre_checkout_query(pre_checkout_query.id, ok=True)

@dp.message(F.successful_payment)
async def successful_payment(message: Message):
    user_id = message.from_user.id
    total_amount = message.successful_payment.total_amount
    
    async with aiosqlite.connect("shop.db") as db:
        async with db.execute("""
            SELECT p.id, p.price, c.quantity 
            FROM cart c JOIN products p ON c.product_id = p.id 
            WHERE c.user_id = ?
        """, (user_id,)) as cursor:
            items = await cursor.fetchall()
        
        await db.execute(
            "INSERT INTO orders (user_id, total_amount, status, created_at, payment_method) "
            "VALUES (?, ?, 'paid', ?, 'Telegram')",
            (user_id, total_amount, datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        )
        order_id = (await db.execute("SELECT last_insert_rowid()")).fetchone()[0]
        
        for item in items:
            await db.execute(
                "INSERT INTO order_items (order_id, product_id, quantity, price) VALUES (?, ?, ?, ?)",
                (order_id, item[0], item[2], item[1])
            )
        
        await db.execute("DELETE FROM cart WHERE user_id = ?", (user_id,))
        await db.commit()
    
    await message.answer(f"""
✅ <b>Thanh toán thành công!</b>

Mã đơn hàng: <b>#{order_id}</b>
Tổng tiền: <b>{total_amount:,} VNĐ</b>

Cảm ơn bạn đã mua hàng! ❤️
    """, reply_markup=main_menu())

# ================== MY ORDERS ==================
@dp.callback_query(F.data == "my_orders")
async def my_orders(callback: CallbackQuery):
    user_id = callback.from_user.id
    async with aiosqlite.connect("shop.db") as db:
        async with db.execute("""
            SELECT order_id, total_amount, status, created_at 
            FROM orders WHERE user_id = ? ORDER BY order_id DESC
        """, (user_id,)) as cursor:
            orders = await cursor.fetchall()
    
    if not orders:
        return await callback.message.edit_text("Bạn chưa có đơn hàng nào.", reply_markup=main_menu())
    
    text = "📦 <b>Đơn hàng của bạn</b>\n\n"
    for o in orders:
        text += f"#{o[0]} • {o[1]:,}đ • <b>{o[2].upper()}</b>\n{o[3]}\n\n"
    
    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Menu chính", callback_data="main")]
    ]))

# ================== ADMIN ==================
@dp.callback_query(F.data == "admin_orders")
async def admin_all_orders(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        return await callback.answer("⛔️ Không có quyền truy cập!", show_alert=True)
    
    async with aiosqlite.connect("shop.db") as db:
        async with db.execute("""
            SELECT order_id, user_id, total_amount, status, created_at 
            FROM orders ORDER BY order_id DESC
        """) as cursor:
            orders = await cursor.fetchall()
    
    text = "📋 <b>TẤT CẢ ĐƠN HÀNG</b>\n\n"
    kb = []
    for o in orders:
        text += f"#{o[0]} | User: {o[1]} | {o[2]:,}đ | {o[3]}\n"
        kb.append([InlineKeyboardButton(text=f"Quản lý #{o[0]}", callback_data=f"order_detail_{o[0]}")])
    
    kb.append([InlineKeyboardButton(text="🔙 Admin Menu", callback_data="main")])
    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))

@dp.callback_query(F.data == "admin_add_product")
async def add_product_start(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMIN_IDS:
        return await callback.answer("⛔️ Không có quyền!")
    await callback.message.edit_text("Nhập tên sản phẩm:")
    await state.set_state(AdminStates.waiting_for_product_name)

@dp.message(AdminStates.waiting_for_product_name)
async def process_name(message: Message, state: FSMContext):
    await state.update_data(name=message.text)
    await message.answer("Nhập giá sản phẩm (VNĐ):")
    await state.set_state(AdminStates.waiting_for_product_price)

@dp.message(AdminStates.waiting_for_product_price)
async def process_price(message: Message, state: FSMContext):
    try:
        price = int(message.text)
        await state.update_data(price=price)
        await message.answer("Nhập mô tả sản phẩm:")
        await state.set_state(AdminStates.waiting_for_product_desc)
    except:
        await message.answer("❌ Giá phải là số! Nhập lại:")

@dp.message(AdminStates.waiting_for_product_desc)
async def process_desc(message: Message, state: FSMContext):
    data = await state.get_data()
    async with aiosqlite.connect("shop.db") as db:
        await db.execute(
            "INSERT INTO products (name, price, description) VALUES (?, ?, ?)",
            (data['name'], data['price'], message.text)
        )
        await db.commit()
    
    await message.answer(f"✅ Đã thêm sản phẩm: <b>{data['name']}</b>", reply_markup=admin_menu())
    await state.clear()

@dp.callback_query(F.data == "main")
async def back_to_main(callback: CallbackQuery):
    if callback.from_user.id in ADMIN_IDS:
        await callback.message.edit_text("👑 Admin Panel", reply_markup=admin_menu())
    else:
        await callback.message.edit_text("Chọn chức năng:", reply_markup=main_menu())

# ================== CHẠY BOT ==================
async def main():
    await init_db()
    print("🚀 Bot bán hàng Telegram đã khởi động thành công!")
    print("📌 Dùng lệnh /id để lấy ID admin của bạn")
    await dp.start_polling(bot)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
