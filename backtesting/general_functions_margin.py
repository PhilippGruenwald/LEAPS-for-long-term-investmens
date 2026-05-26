import pandas as pd
import yfinance as yf
import os 
import general_functions_options as gfo



#Zinssätze für die Margin-Berechnung
def get_margin_interest_rates(over100k = False):
    ibkr_margin_under_100k = 1.5
    ibkr_margin_over_100k = 1
    #EFFR-Zinssätze aus Excel-Datei laden
    current_dir = os.path.dirname(os.path.abspath(__file__))
    file_path = os.path.join(current_dir, '..', '..', 'data', 'EFFR_rates.xlsx')
    effr_data = pd.read_excel(file_path)

    effr_data = effr_data.rename(columns={'Effective Date': 'Date',
                                          'Rate (%)': 'Rate'})
    
    effr_data['Date'] = pd.to_datetime(effr_data['Date'])
    effr_data = effr_data[['Date', 'Rate']]


    if over100k:
        effr_data['Margin Rate'] = (effr_data['Rate'] + ibkr_margin_over_100k) / 100
    else:
        effr_data['Margin Rate'] = (effr_data['Rate'] + ibkr_margin_under_100k) / 100

    return effr_data




#Margin-Call
# Kritischer Wert: P = L / (1 - M)
def critical_value(loan_value, maintenance_margin):
    critical_price = loan_value / (1 - maintenance_margin)

    return critical_price




#Importiert die historischen Daten eines Aktienkurses von Yahoo Finance und führt erste Berechnungen durch
def get_margin_timeseries(ticker, strategy, leverage, type, start_date, end_date, over100k=False):
    # 1. Daten laden
    data = yf.download(ticker, start=start_date, end=end_date)
    data.columns = data.columns.droplevel(1)



    if strategy == 'buy_and_hold':
        
        # Rolltage von LEAPS identifizieren
        key_options = gfo.get_key_options(gfo.load_options(ticker, type), strategy, 'min_dte', type, leverage, start_date, end_date)
        roll_idx = key_options.groupby('EXPIRE_DATE')['DATE'].idxmin()
        rebalancing_dates = key_options.loc[roll_idx]

        #rebalancing_dates.to_excel('quick.xlsx')

        # 2. Die Margin-Datenbank holen (sollte ein DataFrame mit 'Date' und 'Margin Rate' sein)
        if over100k:
            margin_df = get_margin_interest_rates(over100k=True)
        else:
            margin_df = get_margin_interest_rates(over100k=False)

        # 3. Richtig Mergen (Achtung: yfinance nutzt das Datum als Index!)
        data = data.merge(margin_df[['Date', 'Margin Rate']], 
                          how='left', 
                          left_index=True, 
                          right_on='Date')
        
        # 4. Den Index wieder reparieren und leere Tage füllen
        data.set_index('Date', inplace=True)
        data['Margin Rate'] = data['Margin Rate'].ffill() # Füllt Wochenenden auf!

        # 1. Wir berechnen die Kalendertage, die seit der letzten Zeile vergangen sind
        data['Days_Passed'] = data.index.to_series().diff().dt.days

        # Den allerersten Tag setzen wir manuell auf 1 (da diff() hier NaN ergibt)
        data['Days_Passed'] = data['Days_Passed'].fillna(1)

        # 2. Fester Kreditbetrag
        # VOR der Schleife bereiten wir die Spalten vor
        data['Close_Margin'] = 0.0
        
        # Umwandlung der Rebalancing-Tage in ein Set (macht die Suche in der Schleife 100x schneller)
        rebalance_dates = set(rebalancing_dates['DATE'].dt.normalize())

        # 1. Startwerte an Tag 1 setzen
        current_equity = data['Close'].iloc[0] # Unser anfängliches Eigenkapital
        current_shares = (current_equity * leverage) / data['Close'].iloc[0]
        current_loan = current_equity * (leverage - 1)
        cumulative_interest = 0.0
        margin_call = False
        first_days_of_month = set(data.groupby([data.index.year, data.index.month]).head(1).index.normalize())
        mc_counter = 0

        # 2. Wir iterieren durch die Tage
        for idx, row in data.iterrows():
            
            ######################################################################
            #Margin Gesamtsumme historisieren 

            ######################################################################
            if margin_call:
                if idx.normalize() in first_days_of_month:
                    # Wiedereinstieg am ersten Handelstag des Monats
                    margin_call = False
                    
                    # Wir bauen den Hebel mit dem Restkapital (prev_equity) neu auf
                    current_loan = prev_equity * (leverage - 1)
                    current_shares = (prev_equity * leverage) / row['Close']
                    cumulative_interest = 0.0
                    
                    # Wert für heute schreiben. Zinsen und Kursgewinne greifen ab morgen
                    data.loc[idx, 'Close_Margin'] = prev_equity
                    continue
                else:
                    # Wir bleiben draußen (Cash-Position hält das Restkapital)
                    data.loc[idx, 'Close_Margin'] = prev_equity
                    continue


            # --- TÄGLICHE BERECHNUNG ---
            daily_interest = (current_loan * (row['Margin Rate']) / 365) * row['Days_Passed']
            
            # Auf den laufenden Zins-Berg addieren
            cumulative_interest += daily_interest



            position_value = current_shares * row['Close'] # Bruttowert der Aktien heute
            total_debt = current_loan + cumulative_interest # Gesamtschulden heute
            today_equity = position_value - total_debt # Unser Netto-Eigenkapital heute
            
            if critical_value(current_loan + cumulative_interest,0.25) > (today_equity+total_debt):
                margin_call = True
                residual = today_equity
                data.loc[idx, 'Close_Margin'] = residual
                data.loc[idx, 'Position_Value'] = residual
                prev_equity = residual
                mc_counter += 1
                continue

            
            
            # --- REBALANCING CHECK ---
            if idx in rebalance_dates:
                # An diesem Tag stellen wir den Hebel wieder exakt her.
                # Unser neues Eigenkapital ist das, was die Position heute wert ist.
                
                
                current_loan = today_equity * (leverage - 1)
                current_shares = (today_equity * leverage) / row['Close']
                cumulative_interest = 0.0 # Zinsen gelten als in den neuen Kredit gerollt

            
    

            # Wert fest in den DataFrame schreiben!
            data.loc[idx, 'Close_Margin'] = today_equity
            data.loc[idx, 'Position_Value'] = position_value

        # NACH der Schleife: Performance einmalig für alle Zeilen berechnen
        data['DATE'] = data.index
        data['INDEXED_0'] = (data['Close_Margin'] / data['Close_Margin'].iloc[0]) * 100 - 100
        data['INDEXED_100'] = (data['Close_Margin'] / data['Close_Margin'].iloc[0]) * 100 
        data['Margin_Calls'] = mc_counter
        data['Effective_Leverage'] = data['Position_Value'] / data['Close_Margin']        


    
    return data







