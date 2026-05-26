import glob
import openpyxl
import pandas as pd
from pathlib import Path
import yfinance as yf
import datetime as dt
import openpyxl


#Importiert die historischen Daten eines Aktienkurses von Yahoo Finance und führt erste Berechnungen durch
def load_stock(ticker, start_date, end_date):
    data = yf.download(ticker, start=start_date, end=end_date)
    data.columns = data.columns.droplevel(1)
    data["INDEXED_0"] = data["Close"] / data.iloc[0]["Close"] * 100 -100
    data['INDEXED_100'] = data["Close"] / data.iloc[0]["Close"] * 100
    data['DATE'] = data.index
    return data


