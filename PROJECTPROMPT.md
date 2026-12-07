Please create an application which pulls the news from sites using SEARNXG, based on user prompt(s). Then everyday, it'll write a summary based on the topic of the prompt the user gave (time should be something a user can input). It'll be done through OpenAI API calls the user can set, as well as ID's the users sets. Use a general model + an embedding model to increase efficiency 
The sources pulled must be stated, and an overview of how the sites swing in terms of bias should be provided on inspection of a source. The user should easily be able to exclude sources from future summaries as well. 
Use an agentic loop, to get the details as accurate as possible. This agentic loop should contain a researcher, which analyzes the articles, and a critic which actively tries to disprove the claims. Only when the two agree should the articles be presented

Use Python (FastAPI + APScheduler + SQLite)
The user interface should be a simple Web UI
SearXNG is a Configurable instance
Storage is SQLite