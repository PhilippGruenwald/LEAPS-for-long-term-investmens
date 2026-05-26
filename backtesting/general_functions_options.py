import glob
import pandas as pd
from pathlib import Path

#Ermittelt die Optionen mit einem Ziel-Omega
def omega_filter (df, omega_target, type):
    
    df = df.copy()
    
    if type == "call":
        df = df[df['C_ASK'] > 0]
        omega= (df['UNDERLYING_LAST'] / df['C_ASK']) * df['C_DELTA'] 

    elif type == "put":
        df = df[df['P_ASK'] > 0]
        omega= (df['UNDERLYING_LAST'] / df['P_ASK']) * df['P_DELTA']

    df['OMEGA'] = omega
    
    lower_bound = omega_target
    upper_bound = 1.05 * omega_target

    df = df[(df['OMEGA'] >= lower_bound) & (df['OMEGA'] <= upper_bound)]

    return df


#Importiert die historischen Daten der Optionen eines bestimmten Aktienkurses, bereinigt nach Anforderungen & gibt sie zurück 
#Quelle: OptionsDX
def load_options(ticker, type):
    try:
        options_data_path = Path(f"/Users/gruenwaldp/Desktop/BA/data/optionsDX_{ticker}")
        dataframes = []
        text_files = sorted(glob.glob(str(options_data_path / "**" / "*.txt"), recursive=True))

        #print(f"Gefundene Dateien: {len(text_files)}. Starte den Ladevorgang...")

        for file in text_files:
            #print(f"Lese Datei: {file.split('/')[-1]} ...") 
            df = pd.read_csv(file, engine='pyarrow')
            
            # 1. Spaltennamen bereinigen
            df.columns = df.columns.str.replace('[', '').str.replace(']', '').str.strip()            
            
            # 2. RADIKALER FILTER: Wir behalten NUR die Spalten, die der Backtest nutzt!
            if type == "call":
                cols_to_keep = ['QUOTE_DATE', 'EXPIRE_DATE', 'STRIKE', 'UNDERLYING_LAST', 'C_ASK', 'C_BID', 'C_DELTA','C_IV','C_THETA']
            elif type == "put":
                cols_to_keep = ['QUOTE_DATE', 'EXPIRE_DATE', 'STRIKE', 'UNDERLYING_LAST', 'P_ASK', 'P_BID', 'P_DELTA','P_IV','P_THETA']
            
            # Nur behalten, was auch wirklich in der Datei existiert (verhindert KeyErrors bei alten Dateien)
            cols_to_keep = [c for c in cols_to_keep if c in df.columns]
            df = df[cols_to_keep]

            # 3. Zahlen formatieren
            cols_to_fix = ['C_ASK', 'C_BID', 'C_DELTA', 'C_IV', 'C_THETA', 'P_ASK', 'P_BID', 'P_DELTA', 'P_IV', 'P_THETA', 'UNDERLYING_LAST', 'STRIKE']
            for col in cols_to_fix:
                if col in df.columns:
                    df[col] = pd.to_numeric(df[col], errors='coerce')
                    
            # 4. Datum formatieren
            if 'QUOTE_DATE' in df.columns:
                df['QUOTE_DATE'] = pd.to_datetime(df['QUOTE_DATE'], format='%Y-%m-%d', errors='coerce')
            if 'EXPIRE_DATE' in df.columns:
                df['EXPIRE_DATE'] = pd.to_datetime(df['EXPIRE_DATE'], format='%Y-%m-%d', errors='coerce')
                
            dataframes.append(df)

        #print("Füge alle Jahre zusammen (das geht jetzt blitzschnell)...")
        # Weil die DFs jetzt winzig sind und exakt die gleichen Spalten/Typen haben, rast das hier durch!
        options_df = pd.concat(dataframes, ignore_index=True)
        del dataframes 

        options_df = options_df.rename(columns={'QUOTE_DATE': 'DATE'})        
        
        if type == "call":
            options_df['BID_ASK_SPREAD'] = (options_df['C_ASK'] - options_df['C_BID']) / options_df['C_ASK']
        elif type == "put":
            options_df['BID_ASK_SPREAD'] = (options_df['P_ASK'] - options_df['P_BID']) / options_df['P_ASK']
        
        #print("Ladevorgang erfolgreich abgeschlossen!")
        return options_df
        
    except Exception as e:
        print(f"An error occurred while loading options data: {e}")
        return None
    
# Identifiziert die einzelnen Optionskontrakte, die in einer bestimmten Strategie gehandelt werden
def get_key_options(options_df, strategy, cycle, type, omega, start_date, end_date):
    
    start_date = pd.to_datetime(start_date)
    end_date = pd.to_datetime(end_date)
    # Anpassen des Zeitraums und Reduzieren auf LEAPS für die Buy-and-Hold-Strategie nach der Definition der CBOE & Bollersev & Mikkelsen (1999)
    # LEAPS haben eine Laufzeit von mind. 2 Jahren bei Kauf 
    # " mehr als 9 Monate während der Haltedauer, ansonsten wird gerollt
    if strategy == "buy_and_hold" and cycle == 'min_dte':
        # An Gesamt-Zeitraum anpassen
        options_df = options_df[(options_df['DATE'] >= start_date) & (options_df['DATE'] <= end_date)]
        # Reduzieren auf LEAPS-Startpunkte (Definition: Laufzeit von mind. 2 Jahren bei Kauf)
        options_df = options_df[((options_df['EXPIRE_DATE'].dt.year - options_df['DATE'].dt.year) * 12
                                + options_df['EXPIRE_DATE'].dt.month - options_df['DATE'].dt.month >= 24)]

        # Omega-Targeting anwenden
        options_df = omega_filter(options_df, omega, type)

        # Strategie-spezifische Auswahl je Tag
        options_df = options_df.sort_values(by=['DATE', 'EXPIRE_DATE', 'BID_ASK_SPREAD'], ascending=[True, True, True])
        options_df = options_df.drop_duplicates(subset=['DATE'], keep='first').reset_index(drop=True)
        
        # Identifizierung der Rollpunkte: Es wird gerollt, wenn die Restlaufzeit gleich oder weniger als 9 Monate beträgt
        def get_rolled_portfolio(options_df):
            # 1. Start-Option holen (wie besprochen)
            current_option = options_df.iloc[[0]].copy()
            
            # Wir sammeln die Optionen in einer normalen Python-Liste (das ist viel schneller als Pandas-Appends)
            portfolio_log = [current_option] 

            # Das Enddatum unseres Datensatzes, um die Schleife zu stoppen
            max_date = options_df['DATE'].max()
            
            while True:
                # Verfallsdatum der aktuell gehaltenen Option auslesen
                current_expire_date = portfolio_log[-1]['EXPIRE_DATE'].iloc[0]
                
                # Den exakten Roll-Tag berechnen: Verfallsdatum minus 270 Tage
                roll_date = current_expire_date - pd.Timedelta(days=270)
                
                # Wenn das Roll-Datum nach unserem Daten-Ende liegt, sind wir fertig!
                if roll_date > max_date:
                    break
                    
                # In die Zukunft springen: Finde alle Daten ab dem berechneten Roll-Datum
                future_options = options_df[options_df['DATE'] >= roll_date]
                
                # Falls es keine Daten mehr gibt, Schleife abbrechen
                if future_options.empty:
                    break
                    
                # Da das exakte Roll-Datum auf ein Wochenende fallen kann, nehmen wir den ersten 
                # echten Handelstag in unserem Datensatz, der auf oder nach dem Roll-Datum liegt.
                next_trade_date = future_options['DATE'].min()
                
                # Die neue Option für diesen Tag auswählen
                new_option = future_options[future_options['DATE'] == next_trade_date].iloc[[0]].copy()
                
                # Die neue Option unserem Portfolio hinzufügen
                portfolio_log.append(new_option)

            # Am Ende: Die gesammelte Liste in einen sauberen DataFrame verwandeln
            key_options = pd.concat(portfolio_log, ignore_index=True)
    
            return key_options

        key_options = get_rolled_portfolio(options_df)

        #key_options.to_excel('key_points.xlsx')

        return key_options

#key_options = get_key_options(load_options('QQQ', 'call'), 'buy_and_hold','min_dte', 'call', 2, '2012-01-01', '2012-12-31')



def get_option_timeseries(ticker, strategy, cycle, type, omega, start_date, end_date):
    
    # 1. Daten nur EINMAL laden, um enorm viel Ladezeit und Arbeitsspeicher zu sparen
    raw_options = load_options(ticker, type)
    
    # 2. Die Kauf- und Rollzeitpunkte generieren
    key_options = get_key_options(raw_options, strategy, cycle, type, omega, start_date, end_date)

    # 3. Das Enddatum für jede Halteperiode berechnen
    # Wir nehmen die DATE Spalte, schieben sie um 1 nach oben (shift(-1)).
    # Für die allerletzte Option in der Liste gibt es kein "nächstes" Datum, 
    # dort füllen wir die Lücke (fillna) einfach mit dem generellen end_date des Backtests.
    key_options['NEXT_ROLL_DATE'] = key_options['DATE'].shift(-1).fillna(pd.to_datetime(end_date))

    # Liste zum Sammeln der Zeitreihen-Schnipsel (schneller als iteratives DataFrame-Kopieren)
    timeseries_chunks = []

    # 4. Durch die Halteperioden iterieren und die täglichen Daten aus dem Rohdatensatz filtern
    for index, row in key_options.iterrows():
        
        # Filter: Exakte Option (Verfall & Strike) UND der genaue Haltezeitraum
        temp_df = raw_options[
            (raw_options['EXPIRE_DATE'] == row['EXPIRE_DATE']) & 
            (raw_options['DATE'] >= row['DATE']) & 
            (raw_options['DATE'] < row['NEXT_ROLL_DATE']) 
        ].copy()
        
        # 4b. Berechne an jedem Tag die absolute Distanz aller verfügbaren Strikes zum Ursprungs-Strike
        temp_df['STRIKE_DIST'] = (temp_df['STRIKE'] - row['STRIKE']).abs()
        
        # 4c. Sortiere nach Datum und der geringsten Distanz. 
        # Durch drop_duplicates behalten wir pro Tag exakt die Option, die dem Ursprungs-Strike am nächsten ist.
        # Wenn aus 55.0 plötzlich 54.63 wird, greift der Code automatisch die 54.63!
        temp_df = temp_df.sort_values(by=['DATE', 'STRIKE_DIST'])
        option_daily_data = temp_df.drop_duplicates(subset=['DATE'], keep='first').copy()
        
        # Hilfsspalte wieder aufräumen
        option_daily_data = option_daily_data.drop(columns=['STRIKE_DIST'])
        
  
        
        # Den Schnipsel der Liste hinzufügen
        timeseries_chunks.append(option_daily_data)

    # 5. Alle gesammelten Schnipsel zu einem lückenlosen DataFrame zusammenfügen
    options_timeseries = pd.concat(timeseries_chunks, ignore_index=True)
    options_timeseries['OMEGA'] = (options_timeseries['UNDERLYING_LAST'] / options_timeseries['C_ASK']) * options_timeseries['C_DELTA'] if type == "call" else (options_timeseries['UNDERLYING_LAST'] / options_timeseries['P_ASK']) * options_timeseries['P_DELTA']
    
    #options_timeseries.to_excel(f"options_timeseries_{ticker}_{strategy}_{cycle}_{type}_omega{omega}.xlsx", index=False)
    return options_timeseries, raw_options





def get_option_wealth(options_timeseries, raw_options, mode, ticker=None, type=None):
    
    df = options_timeseries.copy()
    df_raw = raw_options.copy()
    order_fee = 0.0065 # 65ct pro Option, siehe Interactive Brokers Gebührenordnung (2026) https://www.interactivebrokers.com/en/pricing/commissions-home.php
    #Hinweis: Da eine relative Berechnung des Wealths erfolgt und Optionen nicht auf 100 angepasst werden, müssen 0.65 USD / 100 
    
    if mode == "fractional_shares":
        
        # Listen zum Sammeln der Daten (viel schneller als df.at in einer Schleife)
        wealth_list = []
        shares_list = []
        
        shares_owned = 1.0  # Wir starten an Tag 1 mit exakt 1 Option
        acc_fees = 0.0 # Wir sammeln die angefallenen Gebühren, um sie am Ende zu überprüfen
        previous_expire = None
        previous_strike = None

        for row in df.itertuples():
            current_expire = row.EXPIRE_DATE
            current_bid = row.C_BID
            current_ask = row.C_ASK
            current_strike = row.STRIKE
            
            # 1. Start des Backtests (Allererster Tag)
            if previous_expire is None:
                # Wealth ist der Wert unserer 1 Option minus der initialen Kaufgebühr
                wealth = (shares_owned * current_bid) - order_fee
                acc_fees += order_fee

            # 2. Ein normaler Handelstag (Wir halten dieselbe Option wie gestern)
            elif current_expire == previous_expire:
                wealth = shares_owned * current_bid 
                
            # 3. Ein Roll-Tag! (Das Verfallsdatum hat sich zu gestern geändert)
            else:
                # a) Was war unser Portfolio gestern am Ende des Tages wert?
                previous_wealth = wealth_list[-1]
                
                # WICHTIG: Sicherheitsnetz gegen leere Daten!
                old_opt_data = df_raw[
                    (df_raw['EXPIRE_DATE'] == previous_expire) & 
                    (df_raw['DATE'] == row.DATE) & 
                    (df_raw['STRIKE'] == previous_strike)
                ]
                
                
                if not old_opt_data.empty:
                    old_option_bid = old_opt_data['C_BID'].iloc[0] if type == "call" else old_opt_data['P_BID'].iloc[0]
                else:
                    # Fallback auf den letzten bekannten Wert
                    old_option_bid = wealth_list[-1] / shares_owned
                    raise Warning(f"Warnung: Kein Bid-Preis für die alte Option am Roll-Tag gefunden.")



                previous_wealth = shares_owned * old_option_bid 


                # b) Wir verkaufen die alte Option (Verkaufsgebühr abziehen)
                cash_from_sale = previous_wealth - (order_fee * shares_owned)
                
                # c) Wir kaufen die neue Option (Kaufgebühr abziehen)
                cash_for_reinvest = cash_from_sale - (order_fee * shares_owned)
                
                # Verkauf + Kauf Gebühren addieren
                acc_fees += (order_fee * shares_owned) * 2 

                # d) Wie viele Bruchteile der NEUEN Option können wir uns leisten?
                shares_owned = cash_from_sale / (current_ask + order_fee)
                
                # Gebühren bereits enthalten
                wealth = shares_owned * current_bid

            # Werte für diese Zeile abspeichern
            wealth_list.append(wealth)
            shares_list.append(shares_owned)
            
            # Für den nächsten Schleifendurchlauf das Datum merken
            previous_expire = current_expire
            previous_strike = current_strike

        # Die berechneten Listen als neue Spalten in den DataFrame einfügen
        df['WEALTH'] = wealth_list
        df['SHARES_OWNED'] = shares_list

        df['INDEXED_0'] = df['WEALTH'] / df['WEALTH'].iloc[0] * 100 - 100
        df['INDEXED_100'] = df['WEALTH'] / df['WEALTH'].iloc[0] * 100

        #df.to_excel(f"wealth_calculation.xlsx", index=False) 

    elif mode == "residual_in_index":
        pass # todo
        


    return df




