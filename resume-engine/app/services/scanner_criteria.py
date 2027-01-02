"""Recover source-backed criteria when the extraction service returns a partial list."""
import re

from .tailor.job_context import TECH
from .tailor.validation import TOOLS

KNOWLEDGE = re.compile(
    r"\b(?:foundation|understanding|knowledge|awareness|familiarity|proficiency|familiar|proficient|"
    r"exposure|theory|principles|interest in)\b", re.I)
INTEREST = re.compile(r"^(?:an? |strong )?(?:interest in|willingness to|passion for|eagerness to|keen to)\b", re.I)
QUALIFICATION_LEAD = re.compile(
    r"^(?:(?:strong|basic|working|good|solid|prior|demonstrated|proven|excellent|sound|deep|practical)\s+)*"
    r"(?:foundation in|understanding of|knowledge of|experience (?:in|with)|ability to|familiarity with|"
    r"proficiency in|hands[- ]on|bachelor|master|ph\.?d|willingness to|interest in|skilled in|"
    r"proficient in|familiar with|\d+\+? years? of experience)\b", re.I)
QUALIFICATION = re.compile(r"\b(?:bachelor|master|ph\.?d|diploma|degree|certification|certified|licen[cs]e)\b", re.I)
EQUIVALENT = re.compile(r"\bor (?:an? )?equivalent (?:practical |work |professional )?experience\b", re.I)
# Each label is a verbatim span of the posting. Keep compound skills intact.
TOPIC = re.compile(
    r"\b(?:REST(?:ful)? (?:APIs?|web services?)|SOAP web services?|SQL Server|NoSQL|"
    r"distributed systems?|microservices?|backend services?|software development|version control|"
    r"unit test(?:s|ing)?|integration test(?:s|ing)?|testing|debugging|troubleshooting|"
    r"object[- ]oriented programming|design patterns|data structures|algorithms|"
    r"(?:database|query) optimi[sz]ation|data cleaning|financial modeling|sales forecasting|customer retention|"
    r"relational databases?|database design|data (?:analysis|visualization|pipelines?|modeling)|"
    r"machine learning|deep learning|natural language processing|artificial intelligence|"
    r"agile|scrum|project management|stakeholder management|requirements gathering|process improvement|"
    r"financial (?:reporting|analysis)|budgeting|forecasting|account reconciliation|"
    r"customer (?:support|service|onboarding)|technical support|issue resolution|ticket resolution|"
    r"API development|team leadership|source control|cross[- ]functional teams?|collaboration|leadership|mentoring|patient care|clinical research|"
    r"computer[- ]aided design|finite element analysis|quality assurance|experimental design|"
    r"statistical analysis|market research|digital marketing|supply chain management|"
    r"Amazon Web Services|Google Cloud|Microsoft Azure|Power BI|React\.js|Vue\.js|GitHub|"
    r"TypeScript|JavaScript|HTML|CSS|Linux|Jira|Selenium|Postman|Testcontainers|Maven|Gradle|"
    r"Hibernate|JPA|Jenkins|GitLab|TensorFlow|scikit-learn|Matplotlib|Simulink|R programming)\b", re.I)
# Preserve short, identifiable actions in local recovery. A tool name alone
# would incorrectly give full credit for a task the candidate never performed.
TASK = re.compile(
    r"\b(?:(?:build|create|design|develop|implement|maintain)(?:ing)? "
    r"(?:(?:REST(?:ful)? )?(?:APIs?|endpoints?)|(?:Power BI |Tableau )?dashboards?|data pipelines?|microservices?)|"
    r"optimi[sz](?:e|ing) (?:SQL queries|database queries|database performance)|"
    r"(?:resolve|resolving|handle|handling) (?:customer (?:issues|complaints|inquiries)|support tickets)|"
    r"(?:write|writing) (?:unit|integration) tests|(?:manage|managing|lead|leading) (?:a )?team)\b", re.I)
CHOICE = re.compile(r"\s*(?:or|/)\s*", re.I)


def local_groups(line):
    """Return exact alternatives together. A slash inside CI/CD or a version stays intact."""
    if re.search(r"\b(?:without|never|no|not|excluding)\b", line, re.I):
        return []
    if QUALIFICATION.search(line):
        return [([line.rstrip(".")], "credential")]
    if KNOWLEDGE.search(line):
        line = re.split(r"\s+for (?:building|creating|developing)\b", line, maxsplit=1, flags=re.I)[0]
        line = re.sub(r"\bor (?:other|related|similar) (?:java )?frameworks?\b", "", line, flags=re.I)
    spans = sorted((m.start(), -m.end(), m[0]) for pattern in (TASK, TOPIC, TECH, TOOLS)
                   for m in pattern.finditer(line))
    groups = []
    end = -1
    for start, stop, term in spans:
        if start < end:
            continue
        gap = line[end:start] if end >= 0 else ""
        if groups and CHOICE.fullmatch(gap):
            groups[-1][0].append(term)
        else:
            groups.append(([term], "work" if TASK.fullmatch(term) else "knowledge"))
        end = -stop
    return groups


def knowledge_request(line, label):
    # A verb in a different clause ("maintainable code") does not change
    # "familiarity with Java" into a requirement for commercial Java experience.
    start = line.casefold().find(label.casefold())
    prefix = line[:max(0, start)]
    clause = re.split(r";|\b(?:but|whereas)\b|,\s+(?=with (?:the )?ability)", prefix, flags=re.I)[-1]
    if not KNOWLEDGE.search(clause + " " + label):
        return False
    if re.search(r"\bor interest in\b", clause, re.I):
        return True
    return not re.search(r"\b(?:hands[- ]on|production|(?:practical |professional )?experience (?:with|in|using))\b",
                         clause, re.I)
