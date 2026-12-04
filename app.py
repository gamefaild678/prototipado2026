import json
import sqlite3
import pandas as pd
import paho.mqtt.client as mqtt
import plotly.express as px
import streamlit as st
import urllib.request
from datetime import datetime

# --- CONFIGURACIÓN BASE DE DATOS LOCAL Y MQTT ---
DB_NAME = "sensores.db"
TOPIC_DATA = "sensores/mediciones"
TOPIC_CONFIG = "sensores/config"

# --- RANGOS ÓPTIMOS BASE ---
RANGOS = {
    "temp": {"min": 14.0, "max": 24.0, "unit": "°C", "nombre": "Temperatura"},
    "humAire": {"min": 55.0, "max": 85.0, "unit": "%", "nombre": "Humedad Aire"},
    "ph": {"min": 5.8, "max": 6.8, "unit": "", "nombre": "pH"},
    "ec": {"min": 2.0, "max": 6.0, "unit": "", "nombre": "Conductividad (EC)"},
    "humSuelo": {"min": 45.0, "max": 75.0, "unit": "%", "nombre": "Humedad Suelo"},
}

# --- GEOLOCALIZACIÓN Y ESTACIÓN ---
@st.cache_data(ttl=3600)
def obtener_contexto_geografico():
    try:
        req = urllib.request.Request("http://ip-api.com/json/", headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=5) as response:
            data = json.loads(response.read().decode())
            lat = data.get("lat", -33.0)
            ciudad = data.get("city", "Viña del Mar")
            pais = data.get("country", "Chile")
    except Exception:
        lat, ciudad, pais = -33.0245, "Viña del Mar", "Chile"

    mes_actual = datetime.now().month
    hemisferio_sur = lat < 0

    if hemisferio_sur:
        if mes_actual in [12, 1, 2]: estacion = "Verano"
        elif mes_actual in [3, 4, 5]: estacion = "Otoño"
        elif mes_actual in [6, 7, 8]: estacion = "Invierno"
        else: estacion = "Primavera"
    else:
        if mes_actual in [12, 1, 2]: estacion = "Invierno"
        elif mes_actual in [3, 4, 5]: estacion = "Primavera"
        elif mes_actual in [6, 7, 8]: estacion = "Verano"
        else: estacion = "Otoño"
        
    return ciudad, pais, estacion

ciudad, pais, estacion = obtener_contexto_geografico()

# --- AJUSTE DINÁMICO DE RANGOS SEGÚN ESTACIÓN ---
if estacion == "Verano":
    RANGOS["temp"]["max"] = 28.0
    RANGOS["humAire"]["min"] = 50.0
elif estacion == "Invierno":
    RANGOS["temp"]["min"] = 10.0
    RANGOS["temp"]["max"] = 20.0

def init_db():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS mediciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
            temp REAL,
            humAire REAL,
            ph REAL,
            ec INTEGER,
            humSuelo REAL
        )
    """)
    conn.commit()
    conn.close()

def on_connect(client, userdata, flags, rc, *args, **kwargs):
    client.subscribe(TOPIC_DATA)

def on_message(client, userdata, msg):
    try:
        data = json.loads(msg.payload.decode())
        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO mediciones (temp, humAire, ph, ec, humSuelo) VALUES (?, ?, ?, ?, ?)",
            (data["temp"], data["humAire"], data["ph"], data["ec"], data["humSuelo"]),
        )
        conn.commit()
        conn.close()
    except Exception as e:
        print("Error MQTT:", e)

@st.cache_resource
def get_mqtt_client():
    init_db()
    try:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    except AttributeError:
        client = mqtt.Client()

    client.on_connect = on_connect
    client.on_message = on_message
    try:
        client.connect("192.168.1.69", 1883, 60)
        client.loop_start()
    except Exception as e:
        st.error(f"Error al conectar al Broker MQTT: {e}")
    return client

mqtt_client = get_mqtt_client()

def publicar_configuracion():
    config = {
        "temp": st.session_state.get("ignore_temp", False),
        "humAire": st.session_state.get("ignore_humAire", False),
        "ph": st.session_state.get("ignore_ph", False),
        "ec": st.session_state.get("ignore_ec", False),
        "humSuelo": st.session_state.get("ignore_humSuelo", False),
    }
    if mqtt_client:
        mqtt_client.publish(TOPIC_CONFIG, json.dumps(config), retain=True)

st.set_page_config(page_title=f"Dashboard Multisensor - {ciudad}", layout="wide")

st.title("🌱 Estación de Monitoreo Agrícola / Ambiental")
st.caption(f"📍 Ubicación detectada: **{ciudad}, {pais}** | 🌤️ Estación: **{estacion}** | Conexión: Arduino Uno R4 WiFi")

def obtener_datos():
    conn = sqlite3.connect(DB_NAME)
    df = pd.read_sql_query("SELECT * FROM mediciones ORDER BY id DESC LIMIT 50", conn)
    conn.close()
    return df

@st.fragment(run_every="2s")
def render_dashboard():
    df = obtener_datos()

    # Mostrar la hora actual que se actualiza cada 2 segundos
    ahora_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    st.markdown(f"**🕒 Hora actual del sistema:** {ahora_str}")

    if df.empty:
        st.warning("Esperando datos del Arduino... Revisa que esté encendido y enviando mensajes MQTT.")
        return

    ultima = df.iloc[0]
    
    # Mostrar la hora del último dato recibido
    try:
        ultima_act = pd.to_datetime(ultima["timestamp"]).strftime("%d/%m/%Y %H:%M:%S")
    except:
        ultima_act = ultima["timestamp"]
        
    st.info(f"**📡 Último dato recibido desde Arduino:** {ultima_act}")

    st.subheader("📊 Mediciones en Tiempo Real y Control de Alertas")
    cols = st.columns(5)

    for idx, (clave, info) in enumerate(RANGOS.items()):
        val = ultima[clave]
        val_str = f"{val} {info['unit']}".strip() if clave != "ec" else f"{int(val)}"

        with cols[idx]:
            st.metric(info["nombre"], val_str)
            st.toggle(
                "Ignorar",
                key=f"ignore_{clave}",
                value=st.session_state.get(f"ignore_{clave}", False),
                on_change=publicar_configuracion,
            )

    st.markdown("---")
    st.subheader("🚨 Estado del Sistema y Alertas")
    alterados = []

    for clave, info in RANGOS.items():
        val = ultima[clave]
        if val < info["min"] or val > info["max"]:
            esta_ignorado = st.session_state.get(f"ignore_{clave}", False)

            if not esta_ignorado:
                estado = "BAJO" if val < info["min"] else "ALTO"
                alterados.append({
                    "param": info["nombre"],
                    "valor": f"{val} {info['unit']}".strip(),
                    "rango": f"{info['min']} a {info['max']} {info['unit']}".strip(),
                    "estado": estado,
                })

    if alterados:
        cols_alt = st.columns(len(alterados))
        for idx, item in enumerate(alterados):
            with cols_alt[idx]:
                st.error(f"**{item['param']}**\n\n• Actual: **{item['valor']}** ({item['estado']})\n\n• Rango ideal: {item['rango']}")
    else:
        st.success("✅ **Todos los parámetros monitoreados están en rango óptimo (o ignorados).**")

    st.markdown("---")
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df_sorted = df.sort_values("timestamp")

    col_g1, col_g2 = st.columns(2)

    fig_temp = px.line(df_sorted, x="timestamp", y=["temp", "humAire"], title="Temperatura (°C) y Humedad Aire (%)")
    fig_temp.update_layout(margin=dict(l=20, r=20, t=40, b=20), legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1), hovermode="x unified")
    with col_g1: st.plotly_chart(fig_temp, width="stretch", key="grafico_temp_hum", config={"displayModeBar": False})

    fig_suelo = px.line(df_sorted, x="timestamp", y=["ph", "humSuelo"], title="pH y Humedad de Suelo (%)")
    fig_suelo.update_layout(margin=dict(l=20, r=20, t=40, b=20), legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1), hovermode="x unified")
    with col_g2: st.plotly_chart(fig_suelo, width="stretch", key="grafico_ph_suelo", config={"displayModeBar": False})

    with st.expander("📋 Ver historial reciente de datos"):
        st.dataframe(df_sorted.tail(15), width="stretch")

render_dashboard()