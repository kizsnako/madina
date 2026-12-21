import streamlit as st

st.set_page_config(
    page_title="Тамақтану калькуляторы",
    page_icon="🥗"
st.subheader("update")
)

st.title("🥗 Тамақтану калькуляторы")
st.write("Күнделікті тұтынған калорияңызды есептеңіз.")

if "foods" not in st.session_state:
    st.session_state.foods = []

name = st.text_input("Аты-жөніңіз")

goal = st.number_input(
    "Күндік калория мақсаты",
    min_value=1,
    value=2000
)

st.subheader("Тағам қосу")

with st.form("food_form"):
    food = st.text_input("Тағам атауы")

    calories = st.number_input(
        "Калория мөлшері (ккал)",
        min_value=0,
        value=100
    )

    submit = st.form_submit_button("Тағам қосу")

if submit:
    if food.strip() == "":
        st.warning("Тағам атауын енгізіңіз.")
    else:
        st.session_state.foods.append({
            "Тағам": food,
            "Калория": calories
        })
        st.success("Тағам қосылды!")

total = sum(item["Калория"] for item in st.session_state.foods)

st.subheader("Күндік нәтиже")

st.metric("Жалпы калория", f"{total} ккал")

if name.strip():
    st.write("Пайдаланушы:", name)

st.progress(min(total / goal, 1.0))

if total <= goal:
    st.success("Күндік мақсатыңыздан аспадыңыз.")
else:
    st.warning("Күндік калория мақсатыңыздан асты.")

if st.session_state.foods:
    st.subheader("Тұтынылған тағамдар")
    st.dataframe(st.session_state.foods)

if st.button("Тізімді тазалау"):
    st.session_state.foods = []
    st.rerun()
