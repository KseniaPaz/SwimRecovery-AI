import os
import asyncio
from datetime import datetime, timedelta, timezone
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove
from supabase import create_client, Client
from google import genai
from google.genai import types as genai_types
from knowledge import SYSTEM_PROMPT

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_KEY"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]

bot = Bot(token=TELEGRAM_TOKEN)
dp = Dispatcher()
supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)
ai_client = genai.Client(api_key=GEMINI_API_KEY)

class Onboarding(StatesGroup):
    weight = State()
    stroke = State()
    sex = State()
    rhr = State()

class MorningLog(StatesGroup):
    rhr = State()
    sleep_hours = State()
    sleep_quality = State()
    soreness = State()

class EveningLog(StatesGroup):
    workout_type = State()
    duration = State()
    rpe = State()

main_kb = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="☀️ Morning Check-In"), KeyboardButton(text="🌙 Evening Check-In")],
        [KeyboardButton(text="📊 My Stats & ACWR"), KeyboardButton(text="⚙️ Update Profile")]
    ],
    resize_keyboard=True
)

def get_athlete(user_id: int):
    res = supabase.table("athletes").select("*").eq("telegram_id", user_id).execute()
    return res.data[0] if res.data else None

def calculate_acwr(user_id: int):
    now = datetime.now(timezone.utc)
    d28 = (now - timedelta(days=28)).isoformat()
    d7 = (now - timedelta(days=7)).isoformat()
    logs = supabase.table("recovery_logs").select("srpe_load, created_at").eq("telegram_id", user_id).eq("log_type", "evening").gte("created_at", d28).execute().data
    if not logs:
        return 0, 0.0
    acute = sum(x["srpe_load"] or 0 for x in logs if x["created_at"] >= d7)
    chronic_weekly = sum(x["srpe_load"] or 0 for x in logs) / 4.0
    acwr = round(acute / chronic_weekly, 2) if chronic_weekly > 0 else 1.0
    return acute, acwr

async def ask_gemini(prompt_text: str) -> str:
    response = await asyncio.to_thread(
        ai_client.models.generate_content,
        model="gemini-2.5-flash",
        contents=prompt_text,
        config=genai_types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            temperature=0.4
        )
    )
    return response.text

@dp.message(Command("start"))
@dp.message(F.text == "⚙️ Update Profile")
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "🏊‍♀️ Welcome to **SwimRecover AI**!\nLet's set up your physiological profile.\n\n1️⃣ Enter your **body weight in kg** (e.g., `58` or `65.5`):",
        parse_mode="Markdown",
        reply_markup=ReplyKeyboardRemove()
    )
    await state.set_state(Onboarding.weight)

@dp.message(Onboarding.weight)
async def process_weight(message: types.Message, state: FSMContext):
    try:
        w = float(message.text.replace(",", "."))
        await state.update_data(weight_kg=w)
        kb = ReplyKeyboardMarkup(
            keyboard=[
                [KeyboardButton(text="Breaststroke"), KeyboardButton(text="Freestyle")],
                [KeyboardButton(text="Backstroke"), KeyboardButton(text="Butterfly")],
                [KeyboardButton(text="IM (Individual Medley)")]
            ],
            resize_keyboard=True
        )
        await message.answer("2️⃣ Select your **primary stroke**:", parse_mode="Markdown", reply_markup=kb)
        await state.set_state(Onboarding.stroke)
    except ValueError:
        await message.answer("Please enter a valid number for weight in kg (e.g., `60`):", parse_mode="Markdown")

@dp.message(Onboarding.stroke)
async def process_stroke(message: types.Message, state: FSMContext):
    await state.update_data(primary_stroke=message.text)
    kb = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="Female"), KeyboardButton(text="Male")]],
        resize_keyboard=True
    )
    await message.answer("3️⃣ Select **biological sex** (for RED-S & recovery calibration):", parse_mode="Markdown", reply_markup=kb)
    await state.set_state(Onboarding.sex)

@dp.message(Onboarding.sex)
async def process_sex(message: types.Message, state: FSMContext):
    await state.update_data(sex=message.text)
    await message.answer(
        "4️⃣ Enter your normal **morning Resting Heart Rate (bpm)** (e.g., `56`). If unsure, type `60`:",
        parse_mode="Markdown",
        reply_markup=ReplyKeyboardRemove()
    )
    await state.set_state(Onboarding.rhr)

@dp.message(Onboarding.rhr)
async def process_rhr(message: types.Message, state: FSMContext):
    try:
        rhr = int(message.text)
        data = await state.get_data()
        supabase.table("athletes").upsert({
            "telegram_id": message.from_user.id,
            "name": message.from_user.first_name,
            "weight_kg": data["weight_kg"],
            "primary_stroke": data["primary_stroke"],
            "sex": data["sex"],
            "baseline_rhr": rhr
        }).execute()
        await state.clear()
        await message.answer(
            "✅ **Profile saved!** Use the menu below for your daily morning and evening check-ins.",
            parse_mode="Markdown",
            reply_markup=main_kb
        )
    except ValueError:
        await message.answer("Please enter a whole number for heart rate (e.g., `58`):", parse_mode="Markdown")

@dp.message(F.text == "☀️ Morning Check-In")
async def morning_start(message: types.Message, state: FSMContext):
    if not get_athlete(message.from_user.id):
        return await cmd_start(message, state)
    await message.answer("☀️ **Morning Check-In**\n1️⃣ Enter your **morning Resting Heart Rate (bpm)**:", parse_mode="Markdown", reply_markup=ReplyKeyboardRemove())
    await state.set_state(MorningLog.rhr)

@dp.message(MorningLog.rhr)
async def m_rhr(message: types.Message, state: FSMContext):
    try:
        await state.update_data(rhr=int(message.text))
        await message.answer("2️⃣ How many **hours did you sleep**? (e.g., `8` or `7.5`):", parse_mode="Markdown")
        await state.set_state(MorningLog.sleep_hours)
    except ValueError:
        await message.answer("Enter a number (e.g., `58`):")

@dp.message(MorningLog.sleep_hours)
async def m_sleep_h(message: types.Message, state: FSMContext):
    try:
        await state.update_data(sleep_hours=float(message.text.replace(",", ".")))
        kb = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=str(i)) for i in range(1, 6)]], resize_keyboard=True)
        await message.answer("3️⃣ Rate your **Sleep Quality** (1 = terrible, 5 = great):", parse_mode="Markdown", reply_markup=kb)
        await state.set_state(MorningLog.sleep_quality)
    except ValueError:
        await message.answer("Enter hours as a number (e.g., `8.5`):")

@dp.message(MorningLog.sleep_quality)
async def m_sleep_q(message: types.Message, state: FSMContext):
    if message.text not in ["1", "2", "3", "4", "5"]:
        return await message.answer("Select a number from 1 to 5:")
    await state.update_data(sleep_quality=int(message.text))
    kb = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=str(i)) for i in range(1, 6)]], resize_keyboard=True)
    await message.answer("4️⃣ Rate your **Muscle Soreness / DOMS** (1 = fresh, 5 = very sore):", parse_mode="Markdown", reply_markup=kb)
    await state.set_state(MorningLog.soreness)

@dp.message(MorningLog.soreness)
async def m_soreness(message: types.Message, state: FSMContext):
    if message.text not in ["1", "2", "3", "4", "5"]:
        return await message.answer("Select a number from 1 to 5:")
    data = await state.get_data()
    soreness = int(message.text)
    athlete = get_athlete(message.from_user.id)
    await message.answer("⏳ Analyzing your morning biometrics...", reply_markup=main_kb)
    prompt = (
        f"MORNING CHECK-IN:\nAthlete: Weight={athlete['weight_kg']}kg, Stroke={athlete['primary_stroke']}, "
        f"Sex={athlete['sex']}, Baseline RHR={athlete['baseline_rhr']} bpm.\n"
        f"Today: Morning RHR={data['rhr']} bpm, Sleep={data['sleep_hours']}h (Quality {data['sleep_quality']}/5), Soreness={soreness}/5.\n"
        f"Provide a concise 3-bullet Morning Readiness & Pre-Practice tip."
    )
    advice = await ask_gemini(prompt)
    supabase.table("recovery_logs").insert({
        "telegram_id": message.from_user.id,
        "log_type": "morning",
        "rhr": data["rhr"],
        "sleep_hours": data["sleep_hours"],
        "sleep_quality": data["sleep_quality"],
        "soreness": soreness,
        "ai_advice": advice
    }).execute()
    await state.clear()
    await message.answer(advice)

@dp.message(F.text == "🌙 Evening Check-In")
async def evening_start(message: types.Message, state: FSMContext):
    if not get_athlete(message.from_user.id):
        return await cmd_start(message, state)
    kb = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Aerobic / Endurance"), KeyboardButton(text="Lactate / VO2 Max")],
            [KeyboardButton(text="Sprint / Race-Pace"), KeyboardButton(text="Dryland Strength")]
        ],
        resize_keyboard=True
    )
    await message.answer("🌙 **Evening Check-In**\n1️⃣ Select today's primary **workout type**:", parse_mode="Markdown", reply_markup=kb)
    await state.set_state(EveningLog.workout_type)

@dp.message(EveningLog.workout_type)
async def e_type(message: types.Message, state: FSMContext):
    await state.update_data(workout_type=message.text)
    await message.answer("2️⃣ Enter total **practice duration in minutes** (e.g., `120`):", parse_mode="Markdown", reply_markup=ReplyKeyboardRemove())
    await state.set_state(EveningLog.duration)

@dp.message(EveningLog.duration)

async def e_dur(message: types.Message, state: FSMContext):
    try:
        await state.update_data(duration_min=int(message.text))
        kb = ReplyKeyboardMarkup(
        keyboard=[
        [KeyboardButton(text=str(i)) for i in range(1, 6)],
        [KeyboardButton(text=str(i)) for i in range(6, 11)]
        ],
        resize_keyboard=True
        )
        await message.answer("3️⃣ Rate Session Effort (Borg RPE 1–10) (1 = easy, 10 = max effort):", parse_mode="Markdown", reply_markup=kb)
        await state.set_state(EveningLog.rpe)
    except ValueError:
        await message.answer("Enter minutes as a whole number (e.g., 120):")
@dp.message(EveningLog.rpe)
async def e_rpe(message: types.Message, state: FSMContext):
    if message.text not in [str(i) for i in range(1, 11)]:
        return await message.answer("Select a number from 1 to 10:")
    data = await state.get_data()
    rpe = int(message.text)
    srpe_load = rpe * data["duration_min"]
    athlete = get_athlete(message.from_user.id)
    await message.answer("⏳ Calculating workload (sRPE/ACWR) and building recovery protocol...", reply_markup=main_kb)
    supabase.table("recovery_logs").insert({
        "telegram_id": message.from_user.id,
        "log_type": "evening",
        "workout_type": data["workout_type"],
        "duration_min": data["duration_min"],
        "rpe": rpe,
        "srpe_load": srpe_load
    }).execute()
    acute, acwr = calculate_acwr(message.from_user.id)
    prompt = (
    f"EVENING RECOVERY REPORT:\nAthlete: Weight={athlete['weight_kg']}kg, Stroke={athlete['primary_stroke']}, Sex={athlete['sex']}.\n"
    f"Today's Workout: Type={data['workout_type']}, Duration={data['duration_min']} min, RPE={rpe}/10, sRPE Load={srpe_load} AU.\n"
    f"7-Day Acute Load={acute} AU, ACWR={acwr}.\n"
    f"Generate the structured Evening Recovery Protocol (Readiness/Load, Refuel & Rehydrate in exact grams, 2-3 Dryland Exercises for {athlete['primary_stroke']}, CNS & Sleep Target)."
    )
    advice = await ask_gemini(prompt)
    await state.clear()
    await message.answer(advice)
@dp.message(F.text == "📊 My Stats & ACWR")
async def show_stats(message: types.Message):
    athlete = get_athlete(message.from_user.id)
    if not athlete:
        return await message.answer("Please press /start first to create your profile.")
    acute, acwr = calculate_acwr(message.from_user.id)
    await message.answer(
        f"📊 Athlete Profile & Workload\n"
        f"• Weight: {athlete['weight_kg']} kg | Stroke: {athlete['primary_stroke']}\n"
        f"• Baseline RHR: {athlete['baseline_rhr']} bpm\n"
        f"• 7-Day Acute Load: {acute} AU\n"
        f"• Current ACWR: {acwr} (Optimal: 0.80 – 1.30)",
        parse_mode="Markdown"
    )
async def health_check(request):
    return web.Response(text="SwimRecover AI Bot is running!")
async def main():
    app = web.Application()
    app.router.add_get("/", health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 8000))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    await dp.start_polling(bot)
if__name__ == "__main__":
    asyncio.run(main())
