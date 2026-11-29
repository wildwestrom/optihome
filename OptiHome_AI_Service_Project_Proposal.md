**AI Service Project Proposal  
OptiHome: LLM Agent-Powered Housing Search Assistant with Isochrone Filtering**

# **1. Executive Summary (1-Page Summary)**

| **Project Title** | OptiHome: Conversational Housing Search Assistant using Multi-Modal Isochrones & LLM Agents |
| - | - |
| **Project Intro** | OptiHome converts natural language housing preferences into candidate home locations using integrated data analysis. |
| **Applied Tech** | LLM Agent, Tool Calling (Transit/Map APIs), Spatial Isochrone Analysis, Streamlit UI |
| **Subject Area** | \[X\] Public/Transportation   \[X\] Life / Living |
| **Team Name** | OptiHome Team | **Team Members** | Christian Westrom (24013672) |
| **Purpose & Need** | Solves the rigidity and fragmentation of current real estate search tools and map applications, integrating them into a one-stop home search tool. |
| **Project Overview** | 1) Conversational preferences and constraints interview  
2) Structured querying and analysis pipeline  
3) Interactive visualization of possible home locations 4) Qualitative trade-off reporting |
| **Execution Plan** | 7-Week Milestone: **Data Gathering/API Evaluation (W9-10)** → Data Pipeline (W10-11) → Pipeline to prompt generator (W11-12) → Map UI (W12-14) → Testing and polishing (W14-15) |
| **Expected Effect** | Create a quick and satisfying home search experience. Demonstrates practical full-stack AI application. |

# 2. Detailed Proposal

## 1. Purpose & Necessity (Why)

**Problem Recognition (Current Limitations):  
**Current real estate platforms (e.g., Naver Land, Zigbang, Dabang) primarily rely on administrative boundaries (e.g., 동/구) or simple radial distance filters (e.g., within 1 km of a subway station). Home seekers today however, such as young working professionals and newly married couples, face multi-faceted transit constraints. They need to account for actual door-to-door transit times to multiple key locations (workplace, spouse's workplace, family visits, childcare, grocery shopping) while navigating complex budget and property type preferences.  
To find a suitable home, users must manually switch between map navigation apps and real estate platforms, making numerous queries, calculating travel times for dozens of candidate properties, and then must weigh the tradeoffs unique to each area. This manual cross-referencing process takes dozens of hours and often leads to suboptimal decisions.

**Planning Intent & Solution Direction:**

**From preliminary research, it’s clear that the data and tools already exist. Each platform was not built for making queries in bulk, however there are APIs that can be used to get the data necessary. Since these data are scattered in different places, clearly the solution must aggregate, process, and interpret the data in an integrated way. With LLMs, we can dynamically ask questions to the user to gain a better understanding of their situation, and use so-called “system one” models like Jev to make calibrated decisions with the results of our data analysis.**

## 2. Project Overview (What)

**Project Introduction:  
OptiHome** is an AI-powered conversational housing search assistant that combines LLM natural language understanding, a dynamic data pipeline, and data visualization to find the optimal location for a new home.

**Key Features:**

| **Feature** | **Description** |
| - | - |
| **Feature 1: Adaptive Situation and Priority Questioning** | An LLM will ask questions to the user, create structured inputs to a data pipeline, and generate follow-up questions based on the previous answers and results of analysis. |
| **Feature 2: Interactive Map View** | An Isochrone API will be used to generate polygonal areas, effectively visualizing the user’s constraints, possible locations, and exact routes to and from points of interest (POIs). |
| **Feature 3: Constraint Relaxation** | When candidate listings are sparse, the agent interactively suggests adjusting specific constraints (e.g., +10 mins commute or alternative housing type) |
| **Feature 4: Qualitative Assessment** | An LLM can search about the characteristics of a particular neighborhood from blogs and infer what life might be like given what businesses and amenities are available. |


**Market Analysis & Competitive Differentiation:  
**Traditional PropTech apps (Naver Land, Zigbang) focus on listing aggregation and basic geographic radius/administrative zone filtering. They do not support multi-destination commute intersection or qualitative trade-off analysis. OptiHome differentiates itself by introducing isochrone spatial filtering (actual travel time considering transit modes, transfers, and walking) and replacing rigid filter forms with a conversational AI agent.

**Essential Constraints to Solve:  
There are two essential constraints: 1. Finding a home close enough to the user’s workplace to allow them to commute in a reasonable amount of time. 2. Finding a home that the user can afford. At a minimum, this means that we must filter out homes outside the reasonable commute area, as well as homes that are too expensive for the user. Navigating constraints like this is the purpose of what we call the *Data Pipeline*.**


**Data Pipeline Overview:**

**The Data Pipeline is the core of this application. Effectively the results from questioning must be turned into various queries, a flexible model of constraints, areas on a map, and ultimately a list of candidate home locations. With every query and analysis step, we must make decisions and dynamically generate a new prompt until the number of candidates has been sufficiently narrowed down (10–3 candidates). Ultimately, user input will enter the data pipeline in a structured way: coordinates for POIs (work, family, childcare), timestamps (work schedule, family visits), figures (monthly rent budget, deposit budget).**

**Prompt Generator Subsystem:**

**With every output from the data pipeline, we must prompt an LLM in order to respond and ask questions to the user. It’s possible for the pipeline to return too many candidates and too few candidates. With this, we must get the LLM to see this data without excessive noise, and instruct it to ask the user for more information. A system 1 model can also be used in the middle to reduce the amount of thinking an LLM needs to do in many cases. For example, given the data and current preferences, pick multiple options on what to ask the user next. System 1 models are also effective at deciding which constraints are more or less important given the user’s preferences and assigning probabilities as to how flexible they are.**

**User Experience Overview:**

**A user logging into OptiHome will start with a map view, followed shortly by a modal dialogue pop-up. This pop-up is not meant to be annoying, but rather will be the first of a few questions. The questions will be something like this:**

- **“What’s your living situation like currently?”**

- **“What sort of place are you looking to move to?”**

- **“What is your housing budget?”**

- **“What kind of home are you looking for?”**

- **“Where do you work?”**

- **“What time do you have to show up for work?”**

- **“Do you have a spouse?”**

- **“Do you have children that need daycare?” **

**Whenever possible, we parse the user’s response to answer as many questions as possible in order to pass it along to the data pipeline. We can display every intermediate result from the pipeline to the user on the map, in a list on the side, or in a generated report.**

**Development & Technical Environment:**

**When it comes to developer tooling, I already have a development environment that’s comfortable to use, allowing me to start new projects and work on them quickly.**

**Jev is a new AI model developed by TypeSafe.ai. Their main value proposition is that, while LLMs are great at generating text, but terrible at making decisions. Jev solves this by being a general-purpose classifier, trained to make calibrated decisions, and give structured outputs without fail. Jev is purposefully not an LLM, so it can not be used to generate text.**


| **Category** | **Items** |
| - | - |
| **Software Development Environment** | OS | GNU/Linux: LLMs work well with Linux tools and deployment is simpler than on Windows or MacOS |
|  | Developer tooling | Version control: Git, Text editor: Helix, SQLite, Coding Agent |
|  | Languages | Python: Streamlit, TypeScript: Some front-end work will require custom front-end code. |
| **AI Environment** | Models | Gemini Flash for natural language text generation.  
Jev (Typesafe.ai) for decision making without generation. |
| **APIs & Libraries** | Streamlit, TravelTime API, Naver map SDK, TypeSafe SDK, Pandas |


## 3. Execution Strategy (How)

**7-Week Project Development Roadmap:**

| **Phase** | **W9** | **W10** | **W11** | **W12** | **W13** | **W14** | **W15** |
| - | :-: | :-: | :-: | :-: | :-: | :-: | :-: |
| **Data Gathering/API Evaluation** | ■ | ■ |  |  |  |  |  |
| **Basic Data Pipeline** |  | ■ | ■ |  |  |  |  |
| **Pipeline to Prompt Generator** |  |  | ■ | ■ |  |  |  |
| **Map UI Implementation** |  |  |  | ■ | ■ | ■ |  |
| **Testing and Polishing** |  |  |  |  |  | ■ | ■ |

**  
Anticipated Problems & Risk Management:**

| **Category** | **Potential Problem / Risk** | **Resolution Strategy** |
| - | - | - |
| **Technical** | API rate limits and cost | Cache scenarios during development. Mock scenarios during testing. |
| **Technical** | Code maintainability issues (Slop code) | Enforce strict module boundaries. Review every code change made by agents before committing. |
| **Project Management** | Scope creep within the 7-week timeline. | Tighten the data pipeline to be less flexible but consistent. Integrate with less APIs or use static data instead. |
| **Data** | Real-time real estate listing access limitations. | Utilize public housing transaction data and mock listing schemas for demonstration. |



## 4. Deliverables & Expected Outcomes (Output)

**Deliverable Format:  
**A fully functional Streamlit-based web application featuring a guided onboarding flow and an interactive map view displaying travel-time polygons, candidate homes, and a qualitative trade-off report for selected housing listings.

**Expected Effects & Impact:  
**1. Service Impact: Reduces home search and commute evaluation time by over 90% (from months to a few days) while optimizing residential satisfaction. Pressure on less popular areas to increase desirability through amenities, business, or housing prices.  
2. Technical Competency: Identify strengths and weaknesses of LLMs and general-purpose classifiers. Create a highly interactive web user interface. Understand various geospatial data concepts. Learn how to correctly and efficiently wire up a client and server.
